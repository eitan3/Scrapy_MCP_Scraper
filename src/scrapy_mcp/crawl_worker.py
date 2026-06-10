"""Worker subprocess: run one Scrapy job and write its items to a JSON-Lines feed.

Invoked by the parent as::

    python -m scrapy_mcp.crawl_worker <spec.json>

The spec (written by :mod:`scrapy_mcp.runner`) carries the mode, URLs, resolved Scrapy
settings, optional selectors, crawl caps, and the output/meta paths. Running here -- in a
fresh process with its own Twisted reactor -- is what keeps the reactor out of the asyncio
MCP server and sidesteps ``ReactorNotRestartable`` entirely.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

from .jobs import read_meta, update_meta
from .spiders.generic import GenericSpider


def build_settings(spec: dict, output_path: str) -> dict:
    """Resolve the final Scrapy settings: parent-supplied base + feed + mode-specific knobs."""
    settings = dict(spec.get("settings", {}))
    # Stream items to JSON-Lines via our own flush-every-item pipeline (see scrapy_mcp.pipeline)
    # so a running crawl's results are readable in real time.
    settings["ITEM_PIPELINES"] = {"scrapy_mcp.pipeline.JsonLinesWriterPipeline": 100}
    settings["SCRAPY_MCP_OUTPUT"] = output_path
    mode = spec.get("mode")
    if mode in ("fetch", "sitemap"):
        # Let 4xx/5xx responses reach the callback (so we report the status) while still
        # following 3xx redirects normally.
        settings["HTTPERROR_ALLOW_ALL"] = True
    if mode == "crawl":
        settings["DEPTH_LIMIT"] = int(spec.get("max_depth", 2))
        settings["CLOSESPIDER_PAGECOUNT"] = int(spec.get("max_pages", 50))
        # Breadth-first: shallow pages before deep ones, FIFO queues.
        settings.setdefault("DEPTH_PRIORITY", 1)
        settings.setdefault("SCHEDULER_DISK_QUEUE", "scrapy.squeues.PickleFifoDiskQueue")
        settings.setdefault("SCHEDULER_MEMORY_QUEUE", "scrapy.squeues.FifoMemoryQueue")
    return settings


def _summarize_stats(stats: dict) -> dict:
    keys = (
        "item_scraped_count",
        "response_received_count",
        "downloader/request_count",
        "elapsed_time_seconds",
        "finish_reason",
        "log_count/ERROR",
    )
    out: dict = {}
    for key in keys:
        if key in stats:
            value = stats[key]
            out[key] = value if isinstance(value, (int, float, str)) else str(value)
    return out


def run(spec_path: str) -> int:
    with open(spec_path, "r", encoding="utf-8") as fh:
        spec = json.load(fh)

    output_path = spec["output_path"]
    meta_path = spec["meta_path"]

    # Honor a cancel that arrived before we got going (the parent marks the job cancelled but
    # has no pid to kill yet). Don't start the crawl in that case.
    try:
        if read_meta(meta_path).get("state") == "cancelled":
            return 0
    except (OSError, ValueError):
        pass

    # The worker is the sole writer of `pid` (the parent never writes it), which removes the
    # startup read-modify-write race on meta.json.
    update_meta(meta_path, state="running", pid=os.getpid())

    # Import here so module import (e.g. for tests) never instantiates a reactor.
    from scrapy.crawler import CrawlerProcess

    try:
        settings = build_settings(spec, output_path)
        process = CrawlerProcess(settings=settings, install_root_handler=True)
        crawler = process.create_crawler(GenericSpider)
        process.crawl(crawler, spec=spec)
        process.start()  # blocks until the crawl finishes

        stats = crawler.stats.get_stats() if crawler.stats else {}
        summary = _summarize_stats(stats)
        update_meta(
            meta_path,
            state="finished",
            finished_at=time.time(),
            stats=summary,
            finish_reason=summary.get("finish_reason"),
        )
        return 0
    except Exception as exc:  # noqa: BLE001 - record any failure into meta for the parent
        update_meta(
            meta_path,
            state="failed",
            finished_at=time.time(),
            error=f"{type(exc).__name__}: {exc}",
        )
        traceback.print_exc()
        return 1


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python -m scrapy_mcp.crawl_worker <spec.json>", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(run(sys.argv[1]))


if __name__ == "__main__":
    main()
