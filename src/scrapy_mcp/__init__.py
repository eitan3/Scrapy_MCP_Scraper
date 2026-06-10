"""Headless web-scraping MCP server built on Scrapy.

Exposes Scrapy-powered scraping primitives as MCP tools over stdio: fetch a page,
extract data with CSS/XPath selectors, list links, pull tables, read sitemaps,
check robots.txt, and run bounded asynchronous crawls.

Every operation runs in a short-lived Scrapy subprocess (see :mod:`scrapy_mcp.crawl_worker`),
so the Twisted reactor never lives inside the asyncio MCP server and memory is reclaimed
per call -- which keeps the footprint small on weak machines. Rendering (JS execution) is
intentionally not supported.
"""

from __future__ import annotations

__version__ = "0.1.0"

DEFAULT_USER_AGENT = f"scrapy-mcp/{__version__} (+https://github.com/eitan3/Scrapy_MCP_Scraper)"
