"""Discovery tools: ``get_sitemap`` and ``check_robots``."""

from __future__ import annotations

import asyncio
from urllib.parse import urlparse, urlunparse

from ..runner import build_settings, make_spec, run_blocking
from ._common import build_response, clamp, fetch_single, get_settings, validate_url


def register(mcp) -> None:
    @mcp.tool()
    async def get_sitemap(url: str, limit: int = 1000, obey_robots: bool | None = None) -> dict:
        """Fetch a sitemap and return the URLs it lists.

        Handles gzip-compressed sitemaps and recurses one level of <sitemapindex> into its
        child sitemaps. `url` should point at a sitemap (e.g. https://site.com/sitemap.xml).
        `limit`: maximum URLs to return (1-50000). Each entry is
        {"loc": ..., "lastmod": ..., "changefreq": ..., "priority": ...}.
        """

        def work() -> dict:
            target = validate_url(url)
            capped = clamp(int(limit), 1, 50000)
            settings = get_settings()
            scrapy_settings = build_settings(settings, obey_robots=obey_robots)
            spec = make_spec(
                mode="sitemap",
                urls=[target],
                scrapy_settings=scrapy_settings,
                extra={"max_urls": capped, "max_sitemaps": 100},
            )
            records = run_blocking(settings, spec)

            urls = [r for r in records if r.get("kind") == "sitemap_url"]
            errors = [
                {"url": r.get("url"), "error": r.get("error")}
                for r in records
                if r.get("kind") == "error"
            ]
            return {
                "sitemap_url": target,
                "url_count": len(urls),
                # We asked the worker to stop at `limit`; hitting it likely means there are more.
                "truncated": len(urls) >= capped,
                "urls": urls,
                "errors": errors,
            }

        return await asyncio.to_thread(work)

    @mcp.tool()
    async def check_robots(url: str, user_agent: str | None = None) -> dict:
        """Check the site's robots.txt: is `url` crawlable, and what crawl-delay applies?

        `user_agent`: the agent to evaluate rules for (defaults to the server's user agent).
        Returns {allowed, has_robots, crawl_delay, request_rate, sitemaps, robots_url}.
        Sites with no robots.txt are reported as allowed (has_robots=false).
        """

        def work() -> dict:
            from protego import Protego

            target = validate_url(url)
            parts = urlparse(target)
            robots_url = urlunparse((parts.scheme, parts.netloc, "/robots.txt", "", "", ""))
            ua = user_agent or get_settings().user_agent

            # Always read robots.txt itself, regardless of the server's obey-robots policy.
            page = fetch_single(robots_url, obey_robots=False)
            if page["status"] != 200:
                return {
                    "url": target,
                    "robots_url": robots_url,
                    "has_robots": False,
                    "user_agent": ua,
                    "allowed": True,
                    "crawl_delay": None,
                    "request_rate": None,
                    "sitemaps": [],
                    "note": f"No robots.txt (HTTP {page['status']}); allowed by convention.",
                }

            text = build_response(page).text
            rp = Protego.parse(text)
            rate = rp.request_rate(ua)
            return {
                "url": target,
                "robots_url": robots_url,
                "has_robots": True,
                "user_agent": ua,
                "allowed": rp.can_fetch(target, ua),
                "crawl_delay": rp.crawl_delay(ua),
                "request_rate": (
                    {"requests": rate.requests, "seconds": rate.seconds} if rate else None
                ),
                "sitemaps": list(rp.sitemaps),
            }

        return await asyncio.to_thread(work)
