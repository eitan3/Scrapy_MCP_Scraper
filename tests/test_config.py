"""Unit tests for environment-variable configuration parsing."""

from __future__ import annotations

import pytest

from scrapy_mcp.config import load_settings
from scrapy_mcp.errors import ConfigError


def test_defaults():
    s = load_settings(env={})
    assert s.obey_robots is True
    assert s.download_delay == 0.5
    assert s.job_ttl_days == 7.0
    assert s.default_max_pages == 50
    assert s.max_pages_cap == 1000
    assert "scrapy-mcp" in s.user_agent


def test_overrides():
    s = load_settings(
        env={
            "SCRAPY_MCP_OBEY_ROBOTS": "false",
            "SCRAPY_MCP_DOWNLOAD_DELAY": "2.5",
            "SCRAPY_MCP_JOB_TTL_DAYS": "3",
            "SCRAPY_MCP_USER_AGENT": "custom-agent/1.0",
            "SCRAPY_MCP_LOG_LEVEL": "info",
        }
    )
    assert s.obey_robots is False
    assert s.download_delay == 2.5
    assert s.job_ttl_days == 3.0
    assert s.user_agent == "custom-agent/1.0"
    assert s.log_level == "INFO"


def test_default_capped_to_cap():
    s = load_settings(env={"SCRAPY_MCP_DEFAULT_MAX_PAGES": "999999", "SCRAPY_MCP_MAX_PAGES_CAP": "100"})
    assert s.default_max_pages == 100


def test_bad_bool_raises():
    with pytest.raises(ConfigError):
        load_settings(env={"SCRAPY_MCP_OBEY_ROBOTS": "maybe"})


def test_bad_int_raises():
    with pytest.raises(ConfigError):
        load_settings(env={"SCRAPY_MCP_CONCURRENT_REQUESTS": "lots"})


def test_bad_log_level_raises():
    with pytest.raises(ConfigError):
        load_settings(env={"SCRAPY_MCP_LOG_LEVEL": "TRACE"})


def test_to_scrapy_settings():
    s = load_settings(env={"SCRAPY_MCP_USER_AGENT": "ua/1"})
    base = s.to_scrapy_settings()
    assert base["USER_AGENT"] == "ua/1"
    assert base["ROBOTSTXT_OBEY"] is True
    assert base["AUTOTHROTTLE_ENABLED"] is True
