"""File-based store for asynchronous crawl jobs.

Each job is a directory under ``settings.job_dir``::

    <job_dir>/<job_id>/
        meta.json      # state, pid, params, timestamps, stats  (the source of truth)
        results.jsonl  # one scraped item per line (Scrapy feed, written by the worker)
        spec.json      # the worker's input spec
        worker.log     # the worker subprocess's stdout+stderr

Because everything lives on disk, jobs survive an MCP-server restart: ``crawl_status`` and
``crawl_results`` re-read truth from these files. A TTL sweep (default 7 days) runs lazily on
every crawl tool call and at startup, so old jobs are reclaimed even if the server runs for
weeks without restarting.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import JobNotFoundError

META_NAME = "meta.json"
RESULTS_NAME = "results.jsonl"
SPEC_NAME = "spec.json"
LOG_NAME = "worker.log"


# --------------------------------------------------------------------------- paths


def job_path(settings: Settings, job_id: str) -> Path:
    return settings.job_dir / job_id


def _meta_path(settings: Settings, job_id: str) -> Path:
    return job_path(settings, job_id) / META_NAME


# --------------------------------------------------------------------------- meta I/O


def read_meta(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_meta(path: str | Path, meta: dict) -> None:
    """Atomically write meta.json (write to a temp file, then replace)."""
    path = Path(path)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def update_meta(path: str | Path, **changes: Any) -> dict:
    """Read-modify-write meta.json, merging ``changes``. Tolerates a missing file."""
    try:
        meta = read_meta(path)
    except FileNotFoundError:
        meta = {}
    meta.update(changes)
    write_meta(path, meta)
    return meta


# --------------------------------------------------------------------------- lifecycle


def new_job_id() -> str:
    return "job_" + uuid.uuid4().hex[:16]


def create_job(settings: Settings, *, mode: str, params: dict) -> dict:
    """Create a job directory + initial meta (state='starting'). Returns the paths + meta."""
    job_id = new_job_id()
    directory = job_path(settings, job_id)
    directory.mkdir(parents=True, exist_ok=True)
    meta = {
        "job_id": job_id,
        "mode": mode,
        "state": "starting",
        "pid": None,
        "params": params,
        "started_at": time.time(),
        "finished_at": None,
        "stats": {},
        "finish_reason": None,
        "error": None,
    }
    write_meta(directory / META_NAME, meta)
    return {
        "job_id": job_id,
        "dir": directory,
        "meta": meta,
        "meta_path": directory / META_NAME,
        "results_path": directory / RESULTS_NAME,
        "spec_path": directory / SPEC_NAME,
        "log_path": directory / LOG_NAME,
    }


def load_meta(settings: Settings, job_id: str) -> dict:
    path = _meta_path(settings, job_id)
    try:
        return read_meta(path)
    except FileNotFoundError as exc:
        raise JobNotFoundError(
            f"No crawl job {job_id!r} (unknown id, or it was removed by the {settings.job_ttl_days:g}-day TTL)."
        ) from exc


def results_path(settings: Settings, job_id: str) -> Path:
    # Ensure the job exists before handing back a results path.
    load_meta(settings, job_id)
    return job_path(settings, job_id) / RESULTS_NAME


def delete_job(settings: Settings, job_id: str) -> None:
    shutil.rmtree(job_path(settings, job_id), ignore_errors=True)


# --------------------------------------------------------------------------- results


def count_results(path: str | Path) -> int:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except FileNotFoundError:
        return 0


def read_results(path: str | Path, *, cursor: int = 0, limit: int = 100) -> tuple[list[dict], int | None]:
    """Return up to ``limit`` items starting at line ``cursor``, plus the next cursor (or None)."""
    items: list[dict] = []
    next_cursor: int | None = None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            index = 0
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                if index >= cursor:
                    if len(items) >= limit:
                        next_cursor = index
                        break
                    items.append(json.loads(line))
                index += 1
    except FileNotFoundError:
        return [], None
    return items, next_cursor


# --------------------------------------------------------------------------- listing / TTL


def list_jobs(settings: Settings) -> list[dict]:
    directory = settings.job_dir
    if not directory.exists():
        return []
    jobs: list[dict] = []
    for child in directory.iterdir():
        if not child.is_dir():
            continue
        try:
            meta = read_meta(child / META_NAME)
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        jobs.append(meta)
    jobs.sort(key=lambda m: m.get("started_at", 0), reverse=True)
    return jobs


def sweep(settings: Settings, *, now: float | None = None) -> int:
    """Delete job directories older than the TTL. Returns the number removed.

    ``job_ttl_days <= 0`` disables the sweep entirely.
    """
    if settings.job_ttl_days <= 0:
        return 0
    directory = settings.job_dir
    if not directory.exists():
        return 0
    cutoff = (time.time() if now is None else now) - settings.job_ttl_days * 86400
    removed = 0
    for child in directory.iterdir():
        if not child.is_dir():
            continue
        started = _job_age_anchor(child)
        if started is not None and started < cutoff:
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
    return removed


def _job_age_anchor(directory: Path) -> float | None:
    """Timestamp a job is aged against: its ``started_at``, falling back to dir mtime."""
    try:
        meta = read_meta(directory / META_NAME)
        started = meta.get("started_at")
        if isinstance(started, (int, float)):
            return float(started)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    try:
        return directory.stat().st_mtime
    except OSError:
        return None
