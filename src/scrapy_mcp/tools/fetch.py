"""The ``fetch_page`` tool: download one page and return its cleaned content."""

from __future__ import annotations

import asyncio

from ..errors import InvalidArgumentError
from ..parsing import html_to_markdown, html_to_text, truncate
from ._common import build_response, fetch_single, get_settings, validate_url

_FORMATS = ("markdown", "text", "html")


def register(mcp) -> None:
    @mcp.tool()
    async def fetch_page(
        url: str,
        format: str = "markdown",
        max_bytes: int | None = None,
        obey_robots: bool | None = None,
    ) -> dict:
        """Fetch a single web page and return its content (no JavaScript rendering).

        `format`: 'markdown' (default, compact and readable), 'text' (visible text only),
        or 'html' (raw HTML).
        `max_bytes`: cap on returned characters; defaults to the server's SCRAPY_MCP_MAX_BYTES.
        Oversized content is truncated and `truncated` is set to true.
        `obey_robots`: override the server's robots.txt policy for this call only.

        An HTTP error status (404, 500, ...) is returned in `status`, not raised.
        """

        def work() -> dict:
            target = validate_url(url)
            fmt = format.lower().strip()
            if fmt not in _FORMATS:
                raise InvalidArgumentError(f"`format` must be one of {_FORMATS}, got {format!r}.")

            page = fetch_single(target, obey_robots=obey_robots)
            response = build_response(page)
            if fmt == "html":
                content = response.text
            elif fmt == "text":
                content = html_to_text(response)
            else:
                content = html_to_markdown(response.text)

            limit = max_bytes or get_settings().max_bytes
            content, truncated = truncate(content, limit)
            return {
                "url": page["url"],
                "status": page["status"],
                "content_type": page.get("content_type"),
                "format": fmt,
                "content": content,
                "truncated": truncated,
            }

        return await asyncio.to_thread(work)
