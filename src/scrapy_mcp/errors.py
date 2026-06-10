"""Error types surfaced by the Scrapy MCP server."""

from __future__ import annotations


class ScrapyMcpError(Exception):
    """Base class for all errors raised by this server."""


class ConfigError(ScrapyMcpError):
    """Raised when an environment variable is malformed (see :mod:`scrapy_mcp.config`)."""


class WorkerError(ScrapyMcpError):
    """A Scrapy worker subprocess failed, timed out, or produced no usable output.

    Carries the subprocess return code and a (truncated) tail of its stderr so the
    failure can be reported back to the caller without dumping megabytes of logs.
    """

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str | None = None):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class JobNotFoundError(ScrapyMcpError):
    """Raised when a crawl ``job_id`` does not exist (unknown, or already swept by TTL)."""


class InvalidArgumentError(ScrapyMcpError):
    """Raised when a tool is called with arguments that cannot form a valid request."""
