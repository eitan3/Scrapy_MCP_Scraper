"""End-to-end smoke test: launch the MCP server over stdio and call its tools for real.

Hits the network (quotes.toscrape.com, a site built for scraping). Run with:

    uv run python scripts/smoke_mcp.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = "https://quotes.toscrape.com/"


def show(title: str, result) -> dict:
    raw_text = result.content[0].text if result.content else ""
    payload = result.structuredContent
    if payload is None and raw_text:
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            payload = None
    flag = "ERROR" if result.isError else "ok"
    summary = json.dumps(payload, ensure_ascii=False) if payload is not None else repr(raw_text)
    if len(summary) > 400:
        summary = summary[:400] + " …"
    print(f"  [{flag}] {title}: {summary}")
    if result.isError:
        raise SystemExit(f"tool {title} errored: {raw_text}")
    return payload or {}


async def main() -> int:
    env = dict(os.environ)
    env["SCRAPY_MCP_DOWNLOAD_DELAY"] = "0.25"
    # Default: launch via `python -m scrapy_mcp.server`. Override SCRAPY_MCP_SERVER_CMD with a
    # space-separated command (e.g. a path to an installed `scrapy-mcp` console script) to test
    # a packaged install.
    cmd_override = os.environ.get("SCRAPY_MCP_SERVER_CMD")
    if cmd_override:
        parts = cmd_override.split()
        command, args = parts[0], parts[1:]
    else:
        command, args = sys.executable, ["-m", "scrapy_mcp.server"]
    params = StdioServerParameters(command=command, args=args, env=env)

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print(f"TOOLS ({len(names)}): {', '.join(names)}")
            assert len(names) == 10, f"expected 10 tools, got {len(names)}"

            print("\nfetch_page (markdown):")
            r = await session.call_tool("fetch_page", {"url": BASE})
            page = show("fetch_page", r)
            assert page["status"] == 200 and page["content"], "fetch_page returned no content"

            print("\nextract (CSS selectors):")
            r = await session.call_tool(
                "extract",
                {
                    "url": BASE,
                    "selectors": {
                        "first_quote": "span.text::text",
                        "authors": {"css": "small.author::text", "all": True},
                    },
                },
            )
            data = show("extract", r)["data"]
            assert data["first_quote"], "no quote extracted"
            assert len(data["authors"]) >= 5, "expected several authors"

            print("\nextract_links (same domain):")
            r = await session.call_tool(
                "extract_links", {"url": BASE, "same_domain": True, "limit": 50}
            )
            links = show("extract_links", r)
            assert links["link_count"] > 0, "no links found"

            print("\ncheck_robots:")
            r = await session.call_tool("check_robots", {"url": BASE})
            show("check_robots", r)

            print("\nget_sitemap:")
            r = await session.call_tool("get_sitemap", {"url": BASE + "sitemap.xml"})
            show("get_sitemap", r)

            print("\nstart_crawl -> poll -> results:")
            r = await session.call_tool(
                "start_crawl",
                {"start_url": BASE, "max_pages": 5, "max_depth": 1, "same_domain": True},
            )
            started = show("start_crawl", r)
            job_id = started["job_id"]

            deadline = time.monotonic() + 90
            state = started["state"]
            while time.monotonic() < deadline:
                await asyncio.sleep(2)
                r = await session.call_tool("crawl_status", {"job_id": job_id})
                status = show("crawl_status", r)
                state = status["state"]
                if state in ("finished", "failed", "cancelled", "interrupted"):
                    break

            r = await session.call_tool("crawl_results", {"job_id": job_id, "limit": 3})
            res = show("crawl_results", r)
            assert state == "finished", f"crawl ended in state {state!r}"
            assert res["total_scraped"] >= 1, "crawl scraped nothing"

            print("\nALL SMOKE CHECKS PASSED")
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
