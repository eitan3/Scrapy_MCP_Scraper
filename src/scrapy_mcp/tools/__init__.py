"""Tool registry: import every tool module and register its tools on the MCP server."""

from __future__ import annotations

from . import crawl, discovery, extract, fetch, links

_MODULES = [
    fetch,      # fetch_page
    extract,    # extract, extract_tables
    links,      # extract_links
    discovery,  # get_sitemap, check_robots
    crawl,      # start_crawl, crawl_status, crawl_results, cancel_crawl
]


def register_all(mcp) -> None:
    for module in _MODULES:
        module.register(mcp)
