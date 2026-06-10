"""Shared helpers for the tool modules."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from ..errors import InvalidArgumentError, WorkerError
from ..parsing import build_response  # re-exported for convenience
from ..runner import build_settings, make_spec, run_blocking
from ..runtime import get_settings

__all__ = [
    "get_settings",
    "build_response",
    "fetch_single",
    "validate_url",
    "validate_regex",
    "clamp",
]


def validate_regex(pattern: str | None, field: str = "pattern") -> str | None:
    """Reject a malformed regex up front with a clear error (rather than a cryptic re.error)."""
    if pattern is None:
        return None
    try:
        re.compile(pattern)
    except re.error as exc:
        raise InvalidArgumentError(f"`{field}` is not a valid regular expression: {pattern!r} ({exc}).")
    return pattern


def validate_url(url: str) -> str:
    """Ensure ``url`` is a non-empty absolute http(s) URL."""
    if not isinstance(url, str) or not url.strip():
        raise InvalidArgumentError("`url` is required.")
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidArgumentError(
            f"`url` must be an absolute http(s) URL (got {url!r})."
        )
    return url


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def fetch_single(url: str, *, obey_robots: bool | None = None, timeout: float | None = None) -> dict:
    """Download one URL through a Scrapy worker and return its raw ``page`` record.

    Raises :class:`WorkerError` only on a network-level failure (DNS, connection refused, a
    worker crash). An HTTP error *status* (404, 500, ...) is a successful fetch and comes back
    as a normal page record carrying that status.
    """
    settings = get_settings()
    scrapy_settings = build_settings(settings, obey_robots=obey_robots)
    spec = make_spec(mode="fetch", urls=[url], scrapy_settings=scrapy_settings)
    records = run_blocking(settings, spec, timeout=timeout)

    page = next((r for r in records if r.get("kind") == "page"), None)
    if page is not None:
        return page
    err = next((r for r in records if r.get("kind") == "error"), None)
    if err:
        raise WorkerError(
            f"Could not fetch {url}: {err.get('type', 'Error')}: {err.get('error')}"
        )
    raise WorkerError(f"Could not fetch {url}: no response from the site.")
