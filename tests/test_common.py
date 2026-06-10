"""Unit tests for tool helper validation (no network)."""

from __future__ import annotations

import pytest

from scrapy_mcp.errors import InvalidArgumentError
from scrapy_mcp.tools._common import clamp, validate_regex, validate_url


def test_validate_url_accepts_http_https():
    assert validate_url("https://example.com/x") == "https://example.com/x"
    assert validate_url("  http://example.com  ") == "http://example.com"


@pytest.mark.parametrize("bad", ["", "ftp://example.com", "example.com", "/relative", "not a url"])
def test_validate_url_rejects_bad(bad):
    with pytest.raises(InvalidArgumentError):
        validate_url(bad)


def test_validate_regex_ok_and_none():
    assert validate_regex(r"/p\d+$", "pattern") == r"/p\d+$"
    assert validate_regex(None) is None


def test_validate_regex_rejects_bad():
    with pytest.raises(InvalidArgumentError):
        validate_regex("[unclosed", "allow_patterns")


def test_clamp():
    assert clamp(5, 1, 10) == 5
    assert clamp(0, 1, 10) == 1
    assert clamp(99, 1, 10) == 10
