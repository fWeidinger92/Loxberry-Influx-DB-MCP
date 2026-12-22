"""Logging configuration with size-based rotation. Secrets are never logged."""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
from pathlib import Path

from .config import LoggingSettings, log_dir

_SECRET_RE = re.compile(r"(?i)(bearer\s+|imcp_|password[\"'=:\s]+|[?&]p=)[^\s\"'&,]+")


class RedactingFilter(logging.Filter):
    """Defense in depth: redact anything that looks like a token or password."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except (TypeError, ValueError):
            return True
        red = _SECRET_RE.sub(lambda m: m.group(1) + "***", msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


def setup_logging(settings: LoggingSettings, filename: str = "service.log", to_stderr: bool = True) -> Path | None:
    root = logging.getLogger()
    root.setLevel(settings.level)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    redact = RedactingFilter()
    path: Path | None = None
    try:
        d = log_dir()
        d.mkdir(parents=True, exist_ok=True)
        path = d / filename
        fh = logging.handlers.RotatingFileHandler(path, maxBytes=settings.max_bytes,
                                                  backupCount=settings.backup_count, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(redact)
        root.addHandler(fh)
    except OSError as exc:
        print(f"Cannot write log file: {exc}", file=sys.stderr)
        path = None
    if to_stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        sh.addFilter(redact)
        root.addHandler(sh)
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "uvicorn.access", "mcp", "sse_starlette"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return path
