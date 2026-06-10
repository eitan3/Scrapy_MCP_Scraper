"""Server configuration, parsed once from environment variables at startup.

Every knob has a sensible default tuned for a weak, headless host (polite throttling,
robots obeyed, modest concurrency). Operators override any of them with ``SCRAPY_MCP_*``
environment variables -- which is how a ``uvx scrapy-mcp`` deployment is tuned per host.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import DEFAULT_USER_AGENT
from .errors import ConfigError

_PREFIX = "SCRAPY_MCP_"

# Scrapy log levels we accept for SCRAPY_MCP_LOG_LEVEL.
_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(_PREFIX + name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    lowered = raw.casefold()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{_PREFIX}{name} must be a boolean (true/false), got {raw!r}.")


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{_PREFIX}{name} must be an integer, got {raw!r}.") from exc
    if value < minimum:
        raise ConfigError(f"{_PREFIX}{name} must be >= {minimum}, got {value}.")
    return value


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{_PREFIX}{name} must be a number, got {raw!r}.") from exc
    if value < minimum:
        raise ConfigError(f"{_PREFIX}{name} must be >= {minimum}, got {value}.")
    return value


@dataclass(frozen=True)
class Settings:
    """Resolved server settings. Built once via :func:`load_settings`."""

    user_agent: str
    obey_robots: bool
    download_delay: float
    concurrent_requests: int
    concurrent_requests_per_domain: int
    download_timeout: float
    retry_times: int
    autothrottle: bool
    log_level: str

    # How much page text a single tool response may return before truncation. Keeps a
    # giant page from blowing the calling agent's context window.
    max_bytes: int
    # Wall-clock ceiling (seconds) for a blocking single-fetch subprocess.
    request_timeout: float

    # Crawl defaults and hard caps. A caller may lower these but never exceed the cap.
    default_max_pages: int
    max_pages_cap: int
    default_max_depth: int
    max_depth_cap: int

    # Where crawl jobs are persisted (one sub-directory per job).
    job_dir: Path
    job_ttl_days: float

    def to_scrapy_settings(self) -> dict:
        """Base Scrapy settings shared by every mode. Per-call overrides are layered on top."""
        return {
            "USER_AGENT": self.user_agent,
            "ROBOTSTXT_OBEY": self.obey_robots,
            "DOWNLOAD_DELAY": self.download_delay,
            "CONCURRENT_REQUESTS": self.concurrent_requests,
            "CONCURRENT_REQUESTS_PER_DOMAIN": self.concurrent_requests_per_domain,
            "DOWNLOAD_TIMEOUT": self.download_timeout,
            "RETRY_ENABLED": self.retry_times > 0,
            "RETRY_TIMES": self.retry_times,
            "AUTOTHROTTLE_ENABLED": self.autothrottle,
            "AUTOTHROTTLE_TARGET_CONCURRENCY": 1.0,
            "LOG_LEVEL": self.log_level,
            "LOG_ENABLED": True,
            "TELNETCONSOLE_ENABLED": False,
            "HTTPCACHE_ENABLED": False,
            # We never render JS; don't waste memory on a large response cache.
            "DOWNLOAD_MAXSIZE": 0,  # 0 disables Scrapy's own cap; we truncate ourselves.
        }


def load_settings(env: dict[str, str] | None = None) -> Settings:
    """Read ``SCRAPY_MCP_*`` environment variables into a :class:`Settings`.

    Raises :class:`ConfigError` if any variable is present but malformed.
    """
    # ``env`` is accepted for tests; the parsers read os.environ directly, so swap it in.
    if env is not None:
        saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(env)
        try:
            return _load()
        finally:
            os.environ.clear()
            os.environ.update(saved)
    return _load()


def _load() -> Settings:
    log_level = (_env("LOG_LEVEL", "ERROR") or "ERROR").upper()
    if log_level not in _LOG_LEVELS:
        raise ConfigError(
            f"{_PREFIX}LOG_LEVEL must be one of {sorted(_LOG_LEVELS)}, got {log_level!r}."
        )

    job_dir_raw = _env("JOB_DIR")
    job_dir = Path(job_dir_raw) if job_dir_raw else Path(tempfile.gettempdir()) / "scrapy_mcp_jobs"

    max_pages_cap = _env_int("MAX_PAGES_CAP", 1000)
    default_max_pages = min(_env_int("DEFAULT_MAX_PAGES", 50), max_pages_cap)
    max_depth_cap = _env_int("MAX_DEPTH_CAP", 10, minimum=0)
    default_max_depth = min(_env_int("DEFAULT_MAX_DEPTH", 2, minimum=0), max_depth_cap)

    return Settings(
        user_agent=_env("USER_AGENT", DEFAULT_USER_AGENT) or DEFAULT_USER_AGENT,
        obey_robots=_env_bool("OBEY_ROBOTS", True),
        download_delay=_env_float("DOWNLOAD_DELAY", 0.5),
        concurrent_requests=_env_int("CONCURRENT_REQUESTS", 8),
        concurrent_requests_per_domain=_env_int("CONCURRENT_REQUESTS_PER_DOMAIN", 4),
        download_timeout=_env_float("DOWNLOAD_TIMEOUT", 30.0, minimum=1.0),
        retry_times=_env_int("RETRY_TIMES", 2, minimum=0),
        autothrottle=_env_bool("AUTOTHROTTLE", True),
        log_level=log_level,
        max_bytes=_env_int("MAX_BYTES", 50_000, minimum=1000),
        request_timeout=_env_float("REQUEST_TIMEOUT", 60.0, minimum=5.0),
        default_max_pages=default_max_pages,
        max_pages_cap=max_pages_cap,
        default_max_depth=default_max_depth,
        max_depth_cap=max_depth_cap,
        job_dir=job_dir,
        job_ttl_days=_env_float("JOB_TTL_DAYS", 7.0, minimum=0.0),
    )
