"""Structured-extraction tools: ``extract`` (CSS/XPath) and ``extract_tables``."""

from __future__ import annotations

import asyncio
from typing import Any

from ..parsing import apply_selectors, normalize_selectors
from ..parsing import extract_tables as extract_tables_from
from ._common import build_response, clamp, fetch_single, validate_url


def register(mcp) -> None:
    @mcp.tool()
    async def extract(
        url: str,
        selectors: dict[str, Any],
        obey_robots: bool | None = None,
    ) -> dict:
        """Fetch a page and pull structured fields out of it with CSS or XPath selectors.

        `selectors` maps an output field name to a selector. Each value is either:
          - a CSS string, e.g. "h1::text" or "a.product::attr(href)" (returns the first match), or
          - an object: {"css": "...", "all": true} / {"xpath": "//h1/text()", "all": true}
            ("all": true returns every match as a list; default returns the first match).

        Example: {"title": "h1::text", "prices": {"css": ".price::text", "all": true}}
        Returns {"data": {field: value | [values]}}.
        """

        def work() -> dict:
            target = validate_url(url)
            normalized = normalize_selectors(selectors)  # validate before any network call
            page = fetch_single(target, obey_robots=obey_robots)
            response = build_response(page)
            return {
                "url": page["url"],
                "status": page["status"],
                "data": apply_selectors(response, normalized),
            }

        return await asyncio.to_thread(work)

    @mcp.tool()
    async def extract_tables(
        url: str,
        max_tables: int = 20,
        obey_robots: bool | None = None,
    ) -> dict:
        """Fetch a page and extract every HTML <table> as {headers, rows}.

        `max_tables`: cap on how many tables to return (1-100). Each table is
        {"headers": [...], "rows": [[cell, ...], ...], "n_rows": int, "n_cols": int}.
        """

        def work() -> dict:
            target = validate_url(url)
            limit = clamp(int(max_tables), 1, 100)
            page = fetch_single(target, obey_robots=obey_robots)
            response = build_response(page)
            tables = extract_tables_from(response, limit=limit)
            return {
                "url": page["url"],
                "status": page["status"],
                "table_count": len(tables),
                "tables": tables,
            }

        return await asyncio.to_thread(work)
