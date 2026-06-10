"""Prove the server services requests concurrently (i.e. a slow tool doesn't block the loop).

Fires a slow fetch_page and a fast crawl_status at the same time; the fast one must return
well before the slow one finishes. With sync (event-loop-blocking) tools, it would not.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> int:
    env = dict(os.environ)
    params = StdioServerParameters(command=sys.executable, args=["-m", "scrapy_mcp.server"], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            # A slow page (httpbin delays 5s) and a trivially fast status call.
            started = await session.call_tool(
                "start_crawl", {"start_url": "https://quotes.toscrape.com/", "max_pages": 2}
            )
            import json

            job_id = json.loads(started.content[0].text)["job_id"]

            t0 = time.monotonic()
            slow = asyncio.create_task(
                session.call_tool("fetch_page", {"url": "https://httpbin.org/delay/5"})
            )
            await asyncio.sleep(0.2)  # let the slow call get in flight

            status_t0 = time.monotonic()
            await session.call_tool("crawl_status", {"job_id": job_id})
            status_dt = time.monotonic() - status_t0

            await slow
            slow_dt = time.monotonic() - t0

            print(f"slow fetch_page took {slow_dt:.1f}s; concurrent crawl_status took {status_dt:.2f}s")
            assert slow_dt > 4.0, "slow call wasn't actually slow; test inconclusive"
            assert status_dt < 2.0, (
                f"crawl_status blocked for {status_dt:.2f}s behind the slow fetch "
                "-> event loop IS being blocked"
            )
            print("PASS: event loop is not blocked by a slow tool")
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
