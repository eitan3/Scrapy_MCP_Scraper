"""One configurable spider that backs every tool, parameterized by ``spec["mode"]``.

Modes
-----
``fetch``    Download each URL and yield one raw ``page`` record (base64 body + metadata).
             All non-network processing (markdown, selectors, links, tables, robots) happens
             in the parent so it stays testable and reuses :mod:`scrapy_mcp.parsing`.
``sitemap``  Download a sitemap, recurse into sitemap indexes (bounded), yield ``sitemap_url``
             records for every ``<loc>`` discovered.
``crawl``    Bounded BFS: follow in-scope links up to ``max_pages`` / ``max_depth``, yielding a
             compact ``page`` record per page (selector data if requested, else a text excerpt).

The worker (:mod:`scrapy_mcp.crawl_worker`) writes whatever this spider yields to a JSON-Lines
feed; the parent reads it back.
"""

from __future__ import annotations

import base64

import scrapy
from scrapy.http.response.text import TextResponse
from scrapy.linkextractors import LinkExtractor
from scrapy.utils.gz import gunzip
from scrapy.utils.sitemap import Sitemap

from ..parsing import apply_selectors, html_to_text, normalize_selectors, page_title

# A crawl page with no selectors carries a short text excerpt so results stay compact.
_EXCERPT_CHARS = 2000


class GenericSpider(scrapy.Spider):
    name = "generic"

    def __init__(self, spec: dict | None = None, **kwargs):
        super().__init__(**kwargs)
        spec = spec or {}
        self.spec = spec
        self.mode: str = spec.get("mode", "fetch")
        self.urls: list[str] = list(spec.get("urls", []))

        raw_selectors = spec.get("selectors")
        self.selectors = normalize_selectors(raw_selectors) if raw_selectors else None

        # Crawl scoping / caps.
        self.max_pages: int = int(spec.get("max_pages", 50))
        self.max_depth: int = int(spec.get("max_depth", 2))
        self._link_extractor = LinkExtractor(
            allow=tuple(spec.get("allow", []) or ()),
            deny=tuple(spec.get("deny", []) or ()),
            allow_domains=tuple(spec.get("allowed_domains", []) or ()),
            unique=True,
            canonicalize=False,
        )
        self._pages_done = 0

        # Sitemap caps.
        self.max_sitemaps: int = int(spec.get("max_sitemaps", 50))
        self.max_urls: int = int(spec.get("max_urls", 5000))
        self._sitemaps_fetched = 0
        self._sitemap_urls = 0

    # ------------------------------------------------------------------ requests

    def _initial_requests(self):
        callback = {
            "fetch": self.parse_fetch,
            "sitemap": self.parse_sitemap,
            "crawl": self.parse_crawl,
        }.get(self.mode, self.parse_fetch)
        # Redirects are followed normally (the worker enables HTTPERROR_ALLOW_ALL for fetch/
        # sitemap so 4xx/5xx still reach the callback instead of being dropped).
        for url in self.urls:
            yield scrapy.Request(
                url,
                callback=callback,
                errback=self.errback,
                meta={"requested_url": url},
                dont_filter=True,
            )

    async def start(self):
        # Scrapy >= 2.13 entry point (replaces the old start_requests()).
        for request in self._initial_requests():
            yield request

    # ------------------------------------------------------------------ fetch

    def parse_fetch(self, response):
        yield self._page_record(response)

    def _page_record(self, response) -> dict:
        return {
            "kind": "page",
            "url": response.url,
            "requested_url": response.meta.get("requested_url"),
            "status": response.status,
            "encoding": getattr(response, "encoding", "utf-8"),
            "content_type": _content_type(response),
            "body_b64": base64.b64encode(response.body).decode("ascii"),
        }

    # ------------------------------------------------------------------ sitemap

    def parse_sitemap(self, response):
        if response.status != 200:
            yield {
                "kind": "error",
                "url": response.url,
                "error": f"HTTP {response.status} fetching sitemap",
            }
            return
        body = response.body
        if response.url.endswith(".gz") or body[:2] == b"\x1f\x8b":
            try:
                body = gunzip(body)
            except Exception:  # noqa: BLE001 - leave body as-is and let Sitemap try
                pass
        try:
            sitemap = Sitemap(body)
        except Exception as exc:  # noqa: BLE001
            yield {"kind": "error", "url": response.url, "error": f"unparsable sitemap: {exc}"}
            return

        if sitemap.type == "sitemapindex":
            for entry in sitemap:
                if self._sitemaps_fetched >= self.max_sitemaps:
                    return
                loc = entry.get("loc")
                if not loc:
                    continue
                self._sitemaps_fetched += 1
                yield scrapy.Request(loc, callback=self.parse_sitemap, errback=self.errback)
        else:  # urlset
            for entry in sitemap:
                if self._sitemap_urls >= self.max_urls:
                    return
                loc = entry.get("loc")
                if not loc:
                    continue
                self._sitemap_urls += 1
                yield {
                    "kind": "sitemap_url",
                    "loc": loc,
                    "lastmod": entry.get("lastmod"),
                    "changefreq": entry.get("changefreq"),
                    "priority": entry.get("priority"),
                }

    # ------------------------------------------------------------------ crawl

    def parse_crawl(self, response):
        if not isinstance(response, TextResponse):
            return  # binary / non-text page; nothing to extract or follow
        depth = response.meta.get("depth", 0)
        self._pages_done += 1

        item: dict = {
            "kind": "page",
            "url": response.url,
            "status": response.status,
            "depth": depth,
            "title": page_title(response),
        }
        if self.selectors:
            item["data"] = apply_selectors(response, self.selectors)
        else:
            item["text"] = html_to_text(response)[:_EXCERPT_CHARS]
        yield item

        if depth >= self.max_depth or self._pages_done >= self.max_pages:
            return
        for link in self._link_extractor.extract_links(response):
            yield response.follow(link.url, callback=self.parse_crawl, errback=self.errback)

    # ------------------------------------------------------------------ errors

    def errback(self, failure):
        request = getattr(failure, "request", None)
        url = getattr(request, "url", None)
        # Only surface errors for the single-shot modes; crawl failures are noise.
        if self.mode in ("fetch", "sitemap"):
            yield {
                "kind": "error",
                "url": url,
                "error": str(failure.value),
                "type": failure.type.__name__ if failure.type else "Error",
            }


def _content_type(response) -> str | None:
    raw = response.headers.get("Content-Type")
    if raw is None:
        return None
    return raw.decode("latin-1") if isinstance(raw, (bytes, bytearray)) else str(raw)
