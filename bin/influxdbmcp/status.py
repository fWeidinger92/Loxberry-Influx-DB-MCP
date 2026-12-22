"""Small runtime status file written by the service and read by the web UI."""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import atomic_write, state_dir

log = logging.getLogger("influxdbmcp.status")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class StatusTracker:
    """Keeps counters in memory and flushes them to ``status.json`` at most every few seconds."""

    def __init__(self, path: Path | None = None, min_interval: float = 5.0) -> None:
        self.path = path or (state_dir() / "status.json")
        self.min_interval = min_interval
        self._last_flush = 0.0
        self.data: dict[str, Any] = {
            "started_at": _now(),
            "last_successful_query": None,
            "last_error": None,
            "last_error_at": None,
            "tool_calls": 0,
            "queries_ok": 0,
            "queries_failed": 0,
            "queries_rejected": 0,
            "auth_last_used": {},
        }

    def record_query(self, ok: bool, error: str | None = None) -> None:
        if ok:
            self.data["queries_ok"] += 1
            self.data["last_successful_query"] = _now()
        else:
            self.data["queries_failed"] += 1
            self.data["last_error"] = (error or "")[:300]
            self.data["last_error_at"] = _now()
        self.flush()

    def record_rejected(self, reason: str) -> None:
        self.data["queries_rejected"] += 1
        self.data["last_error"] = ("rejected: " + reason)[:300]
        self.data["last_error_at"] = _now()
        self.flush()

    def record_tool_call(self) -> None:
        self.data["tool_calls"] += 1

    def record_auth(self, token_name: str) -> None:
        self.data["auth_last_used"][token_name] = _now()

    def flush(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_flush < self.min_interval:
            return
        self._last_flush = now
        try:
            atomic_write(self.path, json.dumps(self.data, indent=2) + "\n", mode=0o644)
        except OSError as exc:
            log.debug("Could not write status file: %s", exc)


def read_status(path: Path | None = None) -> dict[str, Any]:
    p = path or (state_dir() / "status.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
