"""Shared fixtures: a fake InfluxDB (httpx2.MockTransport) and a live uvicorn server."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn

from influxdbmcp.config import Settings
from influxdbmcp.influx import InfluxClient


class FakeInflux:
    """Answers InfluxDB HTTP API requests from a routing function."""

    def __init__(self, router: Callable[[str], Any] | None = None, admin: bool = False, writable: bool = False):
        self.router = router or (lambda q: {"results": [{"statement_id": 0}]})
        self.admin = admin
        self.writable = writable
        self.queries: list[str] = []
        self.methods: list[str] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.methods.append(request.method)
        if request.url.path == "/ping":
            return httpx2.Response(204, headers={"X-Influxdb-Version": "1.12.4"})
        if request.url.path == "/write":
            return httpx2.Response(204 if self.writable else 403, json={} if self.writable else {"error": "not authorized"})
        q = request.url.params.get("q", "")
        self.queries.append(q)
        if q == "SHOW USERS":
            if self.admin:
                return httpx2.Response(200, json={"results": [{"statement_id": 0, "series": []}]})
            return httpx2.Response(403, json={"error": "error authorizing query: requires admin privilege"})
        result = self.router(q)
        if isinstance(result, httpx2.Response):
            return result
        body = "\n".join(json.dumps(r) for r in (result if isinstance(result, list) else [result]))
        return httpx2.Response(200, text=body)

    def client(self, settings: Settings) -> InfluxClient:
        return InfluxClient(settings.influx, "pw", transport=httpx2.MockTransport(self.handler))


def series(name: str, columns: list[str], values: list[list[Any]], tags: dict | None = None, sid: int = 0) -> dict:
    s: dict[str, Any] = {"name": name, "columns": columns, "values": values}
    if tags:
        s["tags"] = tags
    return {"results": [{"statement_id": sid, "series": [s]}]}


@pytest.fixture
def cfg_dir(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def settings() -> Settings:
    s = Settings()
    s.mcp.timezone = "UTC"
    return s


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    def __init__(self, app: Any):
        self.port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_config=None,
                                                    access_log=False, lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> LiveServer:
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"
