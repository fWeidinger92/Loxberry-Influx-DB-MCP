"""HTTP level tests of the MCP endpoint: authentication, HTTPS enforcement, Host/Origin validation and
real tool calls over Streamable HTTP."""

from __future__ import annotations

import json

import httpx2
import pytest

from influxdbmcp.auth import TokenStore
from influxdbmcp.server import create_app
from influxdbmcp.status import StatusTracker

from .conftest import FakeInflux, LiveServer, series

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
ACCEPT = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
          "X-InfluxDBMCP-Scheme": "https"}


def router(q: str):
    if q == "SHOW MEASUREMENTS":
        return series("measurements", ["name"], [["Wohnzimmer Temperatur"], ["Bad"]])
    return {"results": [{"statement_id": 0}]}


@pytest.fixture
def live(cfg_dir, settings, tmp_path):
    fake = FakeInflux(router)
    status = StatusTracker(tmp_path / "status.json", min_interval=0)
    app, _ = create_app(settings, cfg_dir, status, fake.client(settings))
    token, _info = TokenStore(cfg_dir / "tokens.json").create("vscode")
    with LiveServer(app) as srv:
        yield srv, token, fake, cfg_dir, tmp_path


def post(srv, body, headers):
    return httpx2.post(srv.url + "/mcp", json=body, headers=headers, timeout=10)


def test_healthz_is_public(live):
    srv, *_ = live
    r = httpx2.get(srv.url + "/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.mark.parametrize("auth", [None, "Bearer wrong", "Basic dXNlcjpwYXNz", "Bearer imcp_x y", "bearer"])
def test_rejects_missing_or_invalid_token(live, auth):
    srv, *_ = live
    headers = dict(ACCEPT)
    if auth is not None:
        headers["Authorization"] = auth
    r = post(srv, INIT, headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Bearer")


def test_requires_https_marker_from_proxy(live):
    srv, token, *_ = live
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    headers.pop("X-InfluxDBMCP-Scheme")
    r = post(srv, INIT, headers)
    assert r.status_code == 403


def test_full_tool_call_and_status(live):
    srv, token, fake, _cfg, tmp = live
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    r = post(srv, INIT, headers)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"] == "InfluxDB MCP"
    headers["MCP-Protocol-Version"] = "2025-06-18"
    r = post(srv, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers)
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert len(tools) == 19
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())
    r = post(srv, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                   "params": {"name": "list_measurements", "arguments": {}}}, headers)
    data = json.loads(r.json()["result"]["content"][0]["text"])
    assert data["total"] == 2
    r = post(srv, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                   "params": {"name": "query_influxql", "arguments": {"query": "DROP DATABASE stats4lox"}}}, headers)
    res = r.json()["result"]
    assert res["isError"] and "DROP" in res["content"][0]["text"]
    assert not any("DROP" in q for q in fake.queries)
    status = json.loads((tmp / "status.json").read_text())
    assert status["queries_rejected"] == 1
    assert "vscode" in status["auth_last_used"]


def test_token_revocation_takes_effect_without_restart(live):
    srv, token, _fake, cfg, _tmp = live
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    assert post(srv, INIT, headers).status_code == 200
    assert TokenStore(cfg / "tokens.json").revoke_all() == 1
    assert post(srv, INIT, headers).status_code == 401


def test_dns_rebinding_host_and_origin(live):
    srv, token, *_ = live
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    r = post(srv, INIT, {**headers, "Host": "evil.example.com"})
    assert r.status_code == 421
    r = post(srv, INIT, {**headers, "Origin": "https://evil.example.com"})
    assert r.status_code == 403
    r = post(srv, INIT, {**headers, "Host": "localhost"})
    assert r.status_code == 200
