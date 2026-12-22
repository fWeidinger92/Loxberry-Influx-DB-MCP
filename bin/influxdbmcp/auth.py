"""MCP access tokens and the bearer-token ASGI middleware.

Tokens are 256-bit random values generated with :mod:`secrets`. Only their SHA-256
hash is stored (``tokens.json``); comparison uses :func:`hmac.compare_digest`.
A fast hash is sufficient because tokens are high-entropy random values, not passwords.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import atomic_write, config_dir

TOKEN_PREFIX = "imcp_"
log = logging.getLogger("influxdbmcp.auth")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class TokenInfo:
    id: str
    name: str
    hash: str
    created: str
    prefix: str


class TokenStore:
    """File-backed token store, reloaded automatically when the file changes."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "tokens.json")
        self._mtime: float | None = None
        self._tokens: list[TokenInfo] = []

    def _load(self) -> None:
        try:
            mtime = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            self._tokens, self._mtime = [], None
            return
        if mtime == self._mtime:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = raw.get("tokens", []) if isinstance(raw, dict) else []
            self._tokens = [TokenInfo(**{k: t.get(k, "") for k in TokenInfo.__dataclass_fields__}) for t in items]
        except (OSError, ValueError, TypeError) as exc:
            log.error("Could not read token file %s: %s", self.path, exc)
            self._tokens = []
        self._mtime = mtime

    def list(self) -> list[TokenInfo]:
        self._load()
        return list(self._tokens)

    def verify(self, token: str) -> TokenInfo | None:
        self._load()
        if not token or len(token) > 512:
            return None
        candidate = hash_token(token)
        match = None
        for info in self._tokens:
            if hmac.compare_digest(candidate, info.hash):
                match = info
        return match

    def _save(self, tokens: list[TokenInfo]) -> None:
        data = {"version": 1, "tokens": [t.__dict__ for t in tokens]}
        atomic_write(self.path, json.dumps(data, indent=2) + "\n", mode=0o640)
        self._mtime = None

    def create(self, name: str) -> tuple[str, TokenInfo]:
        name = (name or "").strip()[:80] or "client"
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        info = TokenInfo(
            id=secrets.token_hex(6),
            name=name,
            hash=hash_token(token),
            created=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            prefix=token[: len(TOKEN_PREFIX) + 4],
        )
        tokens = self.list()
        tokens.append(info)
        self._save(tokens)
        return token, info

    def revoke(self, token_id: str) -> bool:
        tokens = self.list()
        remaining = [t for t in tokens if t.id != token_id]
        if len(remaining) == len(tokens):
            return False
        self._save(remaining)
        return True

    def revoke_all(self) -> int:
        count = len(self.list())
        self._save([])
        return count


class BearerAuthMiddleware:
    """ASGI middleware enforcing ``Authorization: Bearer <token>`` on all HTTP requests
    except the unauthenticated ``/healthz`` endpoint."""

    def __init__(self, app: Any, store: TokenStore, on_auth: Any = None,
                 require_https: Any = None) -> None:
        self.app = app
        self.store = store
        self.on_auth = on_auth
        self.require_https = require_https or (lambda: False)
        self._fail_log_times: list[float] = []

    async def _respond(self, send: Any, status: int, body: dict, extra_headers: list | None = None) -> None:
        payload = json.dumps(body).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
        headers += extra_headers or []
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    def _log_failure(self, reason: str, client: str) -> None:
        now = time.monotonic()
        self._fail_log_times = [t for t in self._fail_log_times if now - t < 60]
        if len(self._fail_log_times) < 20:  # avoid log flooding
            log.warning("Authentication failed (%s) from %s", reason, client)
        self._fail_log_times.append(now)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == "/healthz":
            await self._respond(send, 200, {"status": "ok"})
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        client = headers.get(b"x-forwarded-for", b"").decode("latin-1").split(",")[0].strip() or (
            f"{scope['client'][0]}" if scope.get("client") else "unknown"
        )
        if self.require_https():
            proto = headers.get(b"x-influxdbmcp-scheme", b"").decode("latin-1").lower()
            if proto != "https":
                log.warning("Rejected non-HTTPS request from %s", client)
                await self._respond(send, 403, {"error": "HTTPS required. Use the https:// endpoint."})
                return
        auth = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, token = auth.partition(" ")
        info = self.store.verify(token.strip()) if scheme.lower() == "bearer" else None
        if info is None:
            self._log_failure("missing token" if not auth else "invalid token", client)
            await self._respond(
                send,
                401,
                {"error": "Unauthorized: a valid bearer token is required"},
                [(b"www-authenticate", b'Bearer realm="InfluxDB MCP"')],
            )
            return
        scope.setdefault("state", {})["token_name"] = info.name
        if self.on_auth:
            self.on_auth(info)
        await self.app(scope, receive, send)
