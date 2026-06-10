"""Parent-side process control: spawn Scrapy worker subprocesses and read their output.

Blocking tools (fetch, extract, links, tables, sitemap, robots) call :func:`run_blocking`,
which spawns a worker, waits with a wall-clock timeout, and returns the parsed JSON-Lines
records. The crawl tool calls :func:`start_detached`, which fires a worker that writes into a
persistent job directory and returns immediately.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import Settings
from .errors import WorkerError

_WORKER_MODULE = "scrapy_mcp.crawl_worker"
_STDERR_TAIL = 2000


def build_settings(
    settings: Settings,
    *,
    obey_robots: bool | None = None,
    download_delay: float | None = None,
) -> dict:
    """Base Scrapy settings with optional per-call overrides."""
    base = settings.to_scrapy_settings()
    if obey_robots is not None:
        base["ROBOTSTXT_OBEY"] = obey_robots
    if download_delay is not None:
        base["DOWNLOAD_DELAY"] = download_delay
    return base


def make_spec(
    *,
    mode: str,
    urls: list[str],
    scrapy_settings: dict,
    selectors: dict | None = None,
    extra: dict | None = None,
) -> dict:
    spec: dict = {"mode": mode, "urls": urls, "settings": scrapy_settings}
    if selectors:
        spec["selectors"] = selectors
    if extra:
        spec.update(extra)
    return spec


def run_blocking(settings: Settings, spec: dict, *, timeout: float | None = None) -> list[dict]:
    """Run a worker to completion in a temp dir and return its JSON-Lines records.

    Raises :class:`WorkerError` on timeout, or on a non-zero exit that produced no records.
    """
    timeout = timeout if timeout is not None else settings.request_timeout
    with tempfile.TemporaryDirectory(prefix="scrapy_mcp_") as tmp:
        tmp_dir = Path(tmp)
        output_path = tmp_dir / "results.jsonl"
        log_path = tmp_dir / "worker.log"
        spec = dict(spec)
        spec["output_path"] = str(output_path)
        spec["meta_path"] = str(tmp_dir / "meta.json")
        spec_path = tmp_dir / "spec.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")

        # Redirect the worker's stdio to a file (and detach stdin). Anonymous capture pipes
        # interact badly with the parent's stdio when the MCP server is itself a piped child,
        # so a plain file is both safer and gives us a log tail to report on failure.
        with open(log_path, "wb") as log:
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", _WORKER_MODULE, str(spec_path)],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise WorkerError(
                    f"Scrapy worker timed out after {timeout:g}s "
                    f"(raise SCRAPY_MCP_REQUEST_TIMEOUT or lower the workload).",
                    stderr=_tail_file(log_path),
                ) from exc

        records = _read_jsonl(output_path)
        if not records and proc.returncode != 0:
            raise WorkerError(
                f"Scrapy worker exited with code {proc.returncode} and produced no output.",
                returncode=proc.returncode,
                stderr=_tail_file(log_path),
            )
        return records


def start_detached(*, spec: dict, spec_path: Path, log_path: Path) -> int:
    """Write the spec and launch a detached worker for an async crawl. Returns its PID."""
    Path(spec_path).write_text(json.dumps(spec), encoding="utf-8")
    log = open(log_path, "ab")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", _WORKER_MODULE, str(spec_path)],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            **_detach_kwargs(),
        )
    finally:
        log.close()  # the child keeps its own dup of the fd
    return proc.pid


# --------------------------------------------------------------------------- process utils


def _detach_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_pid(pid: int | None) -> None:
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            check=False,
        )
        return
    import signal

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def _pid_alive_windows(pid: int) -> bool:
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return False
    finally:
        kernel32.CloseHandle(handle)


def _tail_file(path: Path, limit: int = _STDERR_TAIL) -> str:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return ""
    return data[-limit:].decode("utf-8", "replace")


def _read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    except FileNotFoundError:
        return []
    return records
