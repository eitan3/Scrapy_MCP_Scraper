"""The ``extract_links`` tool: list the links on a page."""

from __future__ import annotations

import asyncio

from ..parsing import extract_links as extract_links_from
from ._common import build_response, clamp, fetch_single, validate_regex, validate_url


def register(mcp) -> None:
    @mcp.tool()
    async def extract_links(
        url: str,
        same_domain: bool = False,
        pattern: str | None = None,
        limit: int = 200,
        obey_robots: bool | None = None,
    ) -> dict:
        """Fetch a page and return its links (de-duplicated, absolute URLs).

        `same_domain`: keep only links on the same host as `url`.
        `pattern`: keep only links whose URL matches this regular expression.
        `limit`: maximum number of links to return (1-2000).
        Each link is {"url": ..., "text": ..., "nofollow": bool}.
        """

        def work() -> dict:
            target = validate_url(url)
            validate_regex(pattern, "pattern")
            capped = clamp(int(limit), 1, 2000)
            page = fetch_single(target, obey_robots=obey_robots)
            response = build_response(page)
            links = extract_links_from(
                response, same_domain=same_domain, pattern=pattern, limit=capped
            )
            return {
                "url": page["url"],
                "status": page["status"],
                "link_count": len(links),
                "links": links,
            }

        return await asyncio.to_thread(work)
