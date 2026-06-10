"""Asynchronous crawl tools: start_crawl, crawl_status, crawl_results, cancel_crawl.

A crawl runs as a detached Scrapy worker writing into a persistent job directory, so it can
outlive a single tool call and survive an MCP-server restart. Callers start a crawl, poll its
status, then page through results.
"""

from __future__ import annotations

import asyncio
import time
from urllib.parse import urlparse

from .. import jobs
from ..parsing import normalize_selectors
from ..runner import build_settings, kill_pid, make_spec, pid_alive, start_detached
from ._common import clamp, get_settings, validate_regex, validate_url

_TERMINAL = ("finished", "failed", "cancelled", "interrupted")
# How long a worker has to reach the 'running' state before we assume it never started.
_STARTUP_GRACE = 120.0


def _meta_path(settings, job_id):
    return jobs.job_path(settings, job_id) / jobs.META_NAME


def _results_path(settings, job_id):
    return jobs.job_path(settings, job_id) / jobs.RESULTS_NAME


def register(mcp) -> None:
    @mcp.tool()
    async def start_crawl(
        start_url: str,
        allow_patterns: list[str] | None = None,
        deny_patterns: list[str] | None = None,
        max_pages: int | None = None,
        max_depth: int | None = None,
        same_domain: bool = True,
        selectors: dict | None = None,
        obey_robots: bool | None = None,
        download_delay: float | None = None,
    ) -> dict:
        """Start a bounded breadth-first crawl. Returns a job_id immediately (non-blocking).

        The crawl follows in-scope links from `start_url` up to `max_pages` / `max_depth`.
          - `allow_patterns` / `deny_patterns`: regexes a link URL must match / must not match.
          - `same_domain` (default true): restrict the crawl to `start_url`'s host.
          - `selectors`: same format as the `extract` tool; when given, each crawled page yields
            the extracted `data`. Otherwise each page yields a short text excerpt.
          - `obey_robots`, `download_delay`: per-crawl overrides of the server defaults.

        Poll progress with `crawl_status(job_id)` and read items with `crawl_results(job_id)`.
        """

        def work() -> dict:
            target = validate_url(start_url)
            settings = get_settings()
            jobs.sweep(settings)  # lazy TTL reclaim

            for pattern in allow_patterns or []:
                validate_regex(pattern, "allow_patterns")
            for pattern in deny_patterns or []:
                validate_regex(pattern, "deny_patterns")
            if selectors:
                normalize_selectors(selectors)  # fail fast on a bad selector spec

            pages = clamp(
                settings.default_max_pages if max_pages is None else int(max_pages),
                1,
                settings.max_pages_cap,
            )
            depth = clamp(
                settings.default_max_depth if max_depth is None else int(max_depth),
                0,
                settings.max_depth_cap,
            )
            allowed_domains = [urlparse(target).netloc] if same_domain else []

            params = {
                "start_url": target,
                "allow_patterns": allow_patterns or [],
                "deny_patterns": deny_patterns or [],
                "max_pages": pages,
                "max_depth": depth,
                "same_domain": same_domain,
                "has_selectors": bool(selectors),
            }
            job = jobs.create_job(settings, mode="crawl", params=params)

            scrapy_settings = build_settings(
                settings, obey_robots=obey_robots, download_delay=download_delay
            )
            spec = make_spec(
                mode="crawl",
                urls=[target],
                scrapy_settings=scrapy_settings,
                selectors=selectors,
                extra={
                    "allow": allow_patterns or [],
                    "deny": deny_patterns or [],
                    "allowed_domains": allowed_domains,
                    "max_pages": pages,
                    "max_depth": depth,
                },
            )
            spec["output_path"] = str(job["results_path"])
            spec["meta_path"] = str(job["meta_path"])

            # The worker records its own pid (sole writer) when it reaches 'running'.
            start_detached(spec=spec, spec_path=job["spec_path"], log_path=job["log_path"])

            return {
                "job_id": job["job_id"],
                "state": "starting",
                "start_url": target,
                "max_pages": pages,
                "max_depth": depth,
                "message": (
                    "Crawl started. Poll crawl_status(job_id); "
                    "read crawl_results(job_id) as items accumulate or when finished."
                ),
            }

        return await asyncio.to_thread(work)

    @mcp.tool()
    async def crawl_status(job_id: str) -> dict:
        """Report a crawl's state and progress.

        `state` is one of: starting, running, finished, failed, cancelled, interrupted.
        ('interrupted' means the worker process died without finishing -- e.g. the machine or
        server restarted; any results gathered so far are still readable.)
        """

        def work() -> dict:
            settings = get_settings()
            jobs.sweep(settings)
            meta = jobs.load_meta(settings, job_id)
            pages = jobs.count_results(_results_path(settings, job_id))

            state = meta.get("state")
            started_at = meta.get("started_at") or 0
            now = time.time()
            new_state = state
            if state == "running" and meta.get("pid") and not pid_alive(meta["pid"]):
                new_state = "interrupted"
            elif state == "starting" and (now - started_at) > _STARTUP_GRACE:
                new_state = "interrupted"
            if new_state != state:
                meta = jobs.update_meta(
                    _meta_path(settings, job_id), state=new_state, finished_at=now
                )
                state = new_state

            finished_at = meta.get("finished_at")
            end = finished_at if finished_at else now
            return {
                "job_id": job_id,
                "state": state,
                "pages_scraped": pages,
                "started_at": started_at,
                "finished_at": finished_at,
                "elapsed_seconds": round(max(0.0, end - started_at), 1),
                "finish_reason": meta.get("finish_reason"),
                "error": meta.get("error"),
                "stats": meta.get("stats", {}),
                "params": meta.get("params", {}),
            }

        return await asyncio.to_thread(work)

    @mcp.tool()
    async def crawl_results(job_id: str, cursor: int = 0, limit: int = 100) -> dict:
        """Page through a crawl's scraped items.

        `cursor`: line offset to start from (use the returned `next_cursor` to continue).
        `limit`: items per page (1-1000). Safe to call while the crawl is still running --
        you get whatever has been written so far.
        """

        def work() -> dict:
            settings = get_settings()
            meta = jobs.load_meta(settings, job_id)
            capped = clamp(int(limit), 1, 1000)
            start = max(0, int(cursor))
            path = _results_path(settings, job_id)
            items, next_cursor = jobs.read_results(path, cursor=start, limit=capped)
            return {
                "job_id": job_id,
                "state": meta.get("state"),
                "count": len(items),
                "cursor": start,
                "next_cursor": next_cursor,
                "total_scraped": jobs.count_results(path),
                "items": items,
            }

        return await asyncio.to_thread(work)

    @mcp.tool()
    async def cancel_crawl(job_id: str) -> dict:
        """Stop a running crawl by killing its worker process. Results so far are kept."""

        def work() -> dict:
            settings = get_settings()
            meta = jobs.load_meta(settings, job_id)
            state = meta.get("state")
            path = _results_path(settings, job_id)
            if state in _TERMINAL:
                return {
                    "job_id": job_id,
                    "state": state,
                    "pages_scraped": jobs.count_results(path),
                    "message": f"Crawl already {state}; nothing to cancel.",
                }
            # Mark cancelled first so a worker that hasn't recorded its pid yet self-aborts.
            jobs.update_meta(
                _meta_path(settings, job_id), state="cancelled", finished_at=time.time()
            )
            kill_pid(meta.get("pid"))
            return {
                "job_id": job_id,
                "state": "cancelled",
                "pages_scraped": jobs.count_results(path),
            }

        return await asyncio.to_thread(work)
