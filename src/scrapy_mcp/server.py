"""MCP server entry point.

Builds a FastMCP server, registers every scraping tool, loads settings from ``SCRAPY_MCP_*``
environment variables, sweeps stale crawl jobs, and runs over stdio.
"""

from __future__ import annotations

import sys

from mcp.server.fastmcp import FastMCP

from . import __version__, jobs
from .config import load_settings
from .errors import ConfigError
from .runtime import set_settings
from .tools import register_all

mcp = FastMCP("scrapy")
register_all(mcp)


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"[scrapy-mcp] configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2)

    set_settings(settings)

    # Reclaim crawl jobs older than the TTL on every startup (the tools also sweep lazily,
    # which covers a server that stays up longer than the TTL).
    try:
        settings.job_dir.mkdir(parents=True, exist_ok=True)
        removed = jobs.sweep(settings)
    except OSError as exc:
        print(f"[scrapy-mcp] warning: could not access job dir {settings.job_dir}: {exc}", file=sys.stderr)
        removed = 0

    try:
        tool_count = len(mcp._tool_manager.list_tools())
    except Exception:  # pragma: no cover - defensive against FastMCP internals changing
        tool_count = "?"

    print(
        f"[scrapy-mcp] v{__version__} | {tool_count} tools | "
        f"robots={'on' if settings.obey_robots else 'off'} | "
        f"delay={settings.download_delay:g}s | jobs={settings.job_dir} "
        f"(ttl {settings.job_ttl_days:g}d, swept {removed})",
        file=sys.stderr,
    )
    mcp.run()  # stdio transport is FastMCP's default


if __name__ == "__main__":
    main()
