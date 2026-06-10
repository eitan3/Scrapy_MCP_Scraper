"""Pure HTML/XML parsing helpers, shared by the worker subprocess and the parent tools.

The crawl worker holds a live Scrapy ``Response``; the parent reconstructs an equivalent
``HtmlResponse`` from a worker record via :func:`build_response`. Both then call the same
functions here, so selector / link / table / markdown logic lives in exactly one place.

Nothing in this module starts a Twisted reactor -- ``scrapy.http`` and ``scrapy.linkextractors``
are import-and-use only -- so the parent process can call these freely.
"""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import urlparse

from scrapy.http import HtmlResponse
from scrapy.linkextractors import LinkExtractor

from .errors import InvalidArgumentError

_WHITESPACE = re.compile(r"\s+")


# --------------------------------------------------------------------------- responses


def build_response(record: dict) -> HtmlResponse:
    """Reconstruct an :class:`~scrapy.http.HtmlResponse` from a worker ``page`` record."""
    body = base64.b64decode(record.get("body_b64", "")) if record.get("body_b64") else b""
    encoding = record.get("encoding") or "utf-8"
    headers = {}
    content_type = record.get("content_type")
    if content_type:
        headers["Content-Type"] = content_type
    return HtmlResponse(
        url=record.get("url") or "about:blank",
        status=record.get("status", 200),
        body=body,
        encoding=encoding,
        headers=headers,
    )


def page_title(response: HtmlResponse) -> str | None:
    title = response.css("title::text").get()
    return _clean(title) if title else None


# --------------------------------------------------------------------------- selectors


def normalize_selectors(selectors: dict[str, Any]) -> dict[str, dict]:
    """Normalize the user-facing ``selectors`` argument into a canonical spec.

    Accepted per-field forms::

        "h1::text"                              # CSS string, first match
        {"css": "a::attr(href)", "all": true}   # CSS, every match
        {"xpath": "//h1/text()"}                # XPath, first match

    Returns ``{name: {"css"|"xpath": str, "all": bool}}``.
    """
    if not isinstance(selectors, dict) or not selectors:
        raise InvalidArgumentError("`selectors` must be a non-empty object of {name: selector}.")
    out: dict[str, dict] = {}
    for name, spec in selectors.items():
        if isinstance(spec, str):
            out[name] = {"css": spec, "all": False}
            continue
        if not isinstance(spec, dict):
            raise InvalidArgumentError(
                f"selector {name!r} must be a CSS string or an object with 'css'/'xpath'."
            )
        css, xpath = spec.get("css"), spec.get("xpath")
        if bool(css) == bool(xpath):
            raise InvalidArgumentError(
                f"selector {name!r} must set exactly one of 'css' or 'xpath'."
            )
        out[name] = {
            ("css" if css else "xpath"): css or xpath,
            "all": bool(spec.get("all", False)),
        }
    return out


def apply_selectors(response: HtmlResponse, selectors: dict[str, dict]) -> dict[str, Any]:
    """Apply a normalized selector spec to a response, returning {name: value | [values]}."""
    result: dict[str, Any] = {}
    for name, spec in selectors.items():
        sel = response.css(spec["css"]) if "css" in spec else response.xpath(spec["xpath"])
        if spec.get("all"):
            result[name] = [_clean(v) for v in sel.getall()]
        else:
            value = sel.get()
            result[name] = _clean(value) if value is not None else None
    return result


# --------------------------------------------------------------------------- links


def extract_links(
    response: HtmlResponse,
    *,
    same_domain: bool = False,
    pattern: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    """Return de-duplicated links on the page using Scrapy's LinkExtractor."""
    allow_domains = []
    if same_domain:
        host = urlparse(response.url).netloc
        if host:
            allow_domains = [host]
    extractor = LinkExtractor(
        allow=(pattern,) if pattern else (),
        allow_domains=allow_domains,
        unique=True,
        canonicalize=False,
    )
    out: list[dict] = []
    for link in extractor.extract_links(response):
        out.append({"url": link.url, "text": _clean(link.text), "nofollow": link.nofollow})
        if limit is not None and len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- tables


def extract_tables(response: HtmlResponse, *, limit: int | None = None) -> list[dict]:
    """Parse every ``<table>`` into {headers, rows}. Best-effort; ignores nested-table noise."""
    tables: list[dict] = []
    for table in response.css("table"):
        headers = [_celltext(c) for c in table.css("thead th")]
        body_rows = table.css("tbody > tr") or table.css("tr")
        rows: list[list[str]] = []
        for tr in body_rows:
            direct_th = tr.xpath("./th")
            direct_td = tr.xpath("./td")
            # A header row inside the body (all <th>, no <td>) becomes the header if we have none.
            if not headers and direct_th and not direct_td:
                headers = [_celltext(c) for c in direct_th]
                continue
            cells = tr.xpath("./th | ./td")
            texts = [_celltext(c) for c in cells]
            if any(texts):
                rows.append(texts)
        if not headers and not rows:
            continue
        n_cols = len(headers) if headers else (max((len(r) for r in rows), default=0))
        tables.append({"headers": headers, "rows": rows, "n_rows": len(rows), "n_cols": n_cols})
        if limit is not None and len(tables) >= limit:
            break
    return tables


# --------------------------------------------------------------------------- text / markdown


def html_to_markdown(html: str) -> str:
    from markdownify import markdownify as _md

    # markdownify's `strip=` only unwraps tags -- it keeps their text, so <script>/<style>
    # source would leak into the output. Remove those subtrees from the DOM first.
    return _md(_drop_noise_subtrees(html), heading_style="ATX").strip()


def _drop_noise_subtrees(html: str) -> str:
    import lxml.html
    from lxml.etree import LxmlError

    try:
        root = lxml.html.fromstring(html)
    except (LxmlError, ValueError):
        return html
    for element in root.xpath("//script | //style | //noscript"):
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)
    return lxml.html.tostring(root, encoding="unicode")


def html_to_text(response: HtmlResponse) -> str:
    """Visible text only: drop script/style/noscript subtrees, collapse whitespace."""
    nodes = response.xpath(
        "//body//text()[not(ancestor::script or ancestor::style or ancestor::noscript)]"
    ).getall()
    if not nodes:  # no <body> (XML, fragments) -- fall back to all text nodes
        nodes = response.xpath(
            "//text()[not(ancestor::script or ancestor::style)]"
        ).getall()
    return _clean(" ".join(nodes))


def truncate(text: str, max_chars: int) -> tuple[str, bool]:
    """Cap ``text`` to ``max_chars`` characters; return (text, was_truncated)."""
    if text is None:
        return "", False
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


# --------------------------------------------------------------------------- internals


def _clean(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE.sub(" ", value).strip()


def _celltext(cell) -> str:
    return _clean(" ".join(cell.css("::text").getall()))
