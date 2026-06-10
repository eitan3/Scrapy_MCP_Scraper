"""Process-wide handle to the resolved :class:`~scrapy_mcp.config.Settings`.

Settings are built once from environment variables at server startup (``server.main``)
and read by every tool. Kept in a tiny module of its own to avoid import cycles.
"""

from __future__ import annotations

from .config import Settings, load_settings

_settings: Settings | None = None


def set_settings(settings: Settings) -> None:
    global _settings
    _settings = settings


def get_settings() -> Settings:
    """Return the active settings, loading defaults on demand.

    Tools call this rather than reaching for env vars directly. If the server did not
    initialise settings (e.g. a unit test importing a tool module), defaults are loaded
    lazily so the call still works.
    """
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings
