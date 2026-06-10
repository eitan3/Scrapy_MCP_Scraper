"""Unit tests for the file-based job store and TTL sweep (no network)."""

from __future__ import annotations

import json
import time

import pytest

from scrapy_mcp import jobs
from scrapy_mcp.config import load_settings
from scrapy_mcp.errors import JobNotFoundError


def make_settings(tmp_path, **extra):
    env = {"SCRAPY_MCP_JOB_DIR": str(tmp_path)}
    env.update(extra)
    return load_settings(env=env)


def test_create_and_load(tmp_path):
    s = make_settings(tmp_path)
    job = jobs.create_job(s, mode="crawl", params={"x": 1})
    meta = jobs.load_meta(s, job["job_id"])
    assert meta["state"] == "starting"
    assert meta["params"] == {"x": 1}


def test_read_results_pagination(tmp_path):
    s = make_settings(tmp_path)
    job = jobs.create_job(s, mode="crawl", params={})
    path = job["results_path"]
    path.write_text("\n".join(json.dumps({"i": i}) for i in range(5)) + "\n", encoding="utf-8")

    items, nxt = jobs.read_results(path, cursor=0, limit=2)
    assert [it["i"] for it in items] == [0, 1] and nxt == 2
    items, nxt = jobs.read_results(path, cursor=2, limit=2)
    assert [it["i"] for it in items] == [2, 3] and nxt == 4
    items, nxt = jobs.read_results(path, cursor=4, limit=2)
    assert [it["i"] for it in items] == [4] and nxt is None
    assert jobs.count_results(path) == 5


def test_sweep_removes_old_keeps_new(tmp_path):
    s = make_settings(tmp_path, SCRAPY_MCP_JOB_TTL_DAYS="7")
    old = jobs.create_job(s, mode="crawl", params={})
    new = jobs.create_job(s, mode="crawl", params={})
    jobs.update_meta(old["meta_path"], started_at=time.time() - 10 * 86400)

    assert jobs.sweep(s) == 1
    assert not (s.job_dir / old["job_id"]).exists()
    assert (s.job_dir / new["job_id"]).exists()


def test_sweep_disabled_when_ttl_zero(tmp_path):
    s = make_settings(tmp_path, SCRAPY_MCP_JOB_TTL_DAYS="0")
    old = jobs.create_job(s, mode="crawl", params={})
    jobs.update_meta(old["meta_path"], started_at=time.time() - 100 * 86400)
    assert jobs.sweep(s) == 0


def test_load_missing_raises(tmp_path):
    s = make_settings(tmp_path)
    with pytest.raises(JobNotFoundError):
        jobs.load_meta(s, "job_nope")
