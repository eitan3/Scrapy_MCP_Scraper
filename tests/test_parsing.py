"""Unit tests for the pure parsing helpers (no network)."""

from __future__ import annotations

import base64

import pytest
from scrapy.http import HtmlResponse

from scrapy_mcp.errors import InvalidArgumentError
from scrapy_mcp.parsing import (
    apply_selectors,
    build_response,
    extract_links,
    extract_tables,
    html_to_markdown,
    html_to_text,
    normalize_selectors,
    page_title,
    truncate,
)


def resp(html: str, url: str = "https://example.com/page") -> HtmlResponse:
    return HtmlResponse(url=url, body=html.encode("utf-8"), encoding="utf-8")


def test_normalize_selectors_forms():
    assert normalize_selectors({"t": "h1::text"}) == {"t": {"css": "h1::text", "all": False}}
    n = normalize_selectors({"h": {"xpath": "//a/@href", "all": True}})
    assert n == {"h": {"xpath": "//a/@href", "all": True}}


def test_normalize_selectors_rejects_both_and_neither():
    with pytest.raises(InvalidArgumentError):
        normalize_selectors({"t": {"css": "a", "xpath": "//a"}})
    with pytest.raises(InvalidArgumentError):
        normalize_selectors({"t": {"all": True}})
    with pytest.raises(InvalidArgumentError):
        normalize_selectors({})


def test_apply_selectors_first_and_all():
    r = resp("<h1>Hi</h1><a href='/x'>x</a><a href='/y'>y</a>")
    n = normalize_selectors({"title": "h1::text", "links": {"css": "a::attr(href)", "all": True}})
    data = apply_selectors(r, n)
    assert data["title"] == "Hi"
    assert data["links"] == ["/x", "/y"]


def test_apply_selectors_missing_is_none():
    data = apply_selectors(resp("<p>x</p>"), normalize_selectors({"missing": "h1::text"}))
    assert data["missing"] is None


def test_extract_links_same_domain():
    r = resp("<a href='https://example.com/a'>a</a><a href='https://other.com/b'>b</a>")
    urls = [link["url"] for link in extract_links(r, same_domain=True)]
    assert "https://example.com/a" in urls
    assert all("other.com" not in u for u in urls)


def test_extract_links_pattern_and_limit():
    html = "".join(f"<a href='https://e.com/p{i}'>{i}</a>" for i in range(5))
    links = extract_links(resp(html), pattern=r"/p[0-2]$", limit=10)
    assert {link["url"] for link in links} == {
        "https://e.com/p0",
        "https://e.com/p1",
        "https://e.com/p2",
    }


def test_extract_tables_thead():
    html = (
        "<table><thead><tr><th>A</th><th>B</th></tr></thead>"
        "<tbody><tr><td>1</td><td>2</td></tr><tr><td>3</td><td>4</td></tr></tbody></table>"
    )
    table = extract_tables(resp(html))[0]
    assert table["headers"] == ["A", "B"]
    assert table["rows"] == [["1", "2"], ["3", "4"]]
    assert table["n_rows"] == 2 and table["n_cols"] == 2


def test_extract_tables_header_row_in_body():
    html = "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
    table = extract_tables(resp(html))[0]
    assert table["headers"] == ["A", "B"]
    assert table["rows"] == [["1", "2"]]


def test_html_to_text_strips_script_and_collapses():
    r = resp("<body><script>var x=1;</script><p>Hello   world</p></body>")
    assert html_to_text(r) == "Hello world"


def test_html_to_markdown():
    md = html_to_markdown("<h1>Title</h1><p>Body</p>")
    assert "# Title" in md
    assert "Body" in md


def test_html_to_markdown_drops_script_and_style():
    md = html_to_markdown(
        "<p>Real</p><script>function track(){alert(1)}</script><style>body{color:red}</style>"
    )
    assert "Real" in md
    assert "track" not in md
    assert "color:red" not in md


def test_html_to_markdown_handles_garbage():
    assert html_to_markdown("") == ""
    # Plain text with no tags should survive.
    assert "hello" in html_to_markdown("hello")


def test_truncate():
    assert truncate("abcdef", 3) == ("abc", True)
    assert truncate("ab", 3) == ("ab", False)
    assert truncate("", 5) == ("", False)


def test_build_response_roundtrip():
    record = {
        "url": "https://e.com/x",
        "status": 200,
        "encoding": "utf-8",
        "body_b64": base64.b64encode(b"<title>T</title><h1>Hi</h1>").decode("ascii"),
    }
    r = build_response(record)
    assert r.css("h1::text").get() == "Hi"
    assert page_title(r) == "T"
