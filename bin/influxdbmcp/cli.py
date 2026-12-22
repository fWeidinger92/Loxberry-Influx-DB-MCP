"""Command line interface.

``serve`` runs the MCP service. All other commands are used by the LoxBerry web UI
(PHP) and print exactly one JSON document to stdout: ``{"ok": true, ...}`` or
``{"ok": false, "error": "..."}``. Input documents are read from stdin as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .auth import TokenStore
from .config import (
    Settings,
    atomic_write,
    config_dir,
    load_password,
    load_settings,
    log_dir,
    save_password,
    save_settings,
)
from .config import _lbhome as config_lbhome
from .influx import InfluxClient, InfluxError
from .semantic import (
    CATEGORIES,
    SEMANTIC_TYPES,
    Building,
    MeasurementCatalog,
    SeriesMeta,
    export_document,
    import_building,
    import_catalog,
    load_building,
    load_catalog,
    save_building,
    save_catalog,
    suggest_for_series,
    suggestion_to_meta,
)
from .service import DataService, ToolError
from .status import read_status

SERVICE_NAME = "influxdbmcp.service"
log = logging.getLogger("influxdbmcp.cli")


class CliError(Exception):
    pass


def _stdin_json() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise CliError("Input must be a JSON object")
    return data


def _lbhome() -> Path:
    return config_lbhome()


def _settings_with_overrides(payload: dict[str, Any]) -> tuple[Settings, str]:
    settings = load_settings()
    if payload.get("settings"):
        merged = settings.model_dump()
        for section, values in payload["settings"].items():
            if isinstance(values, dict) and section in merged:
                merged[section].update(values)
        settings = Settings.model_validate(merged)
    password = load_password()
    if payload.get("password"):
        password = str(payload["password"])
    return settings, password


def _client(settings: Settings, password: str, timeout: float | None = None) -> InfluxClient:
    s = settings.influx
    if timeout:
        s = s.model_copy(update={"timeout_seconds": min(timeout, s.timeout_seconds)})
    return InfluxClient(s, password, settings.resolved_ca_file())


def _systemctl(*args: str, sudo: bool = False) -> tuple[int, str]:
    systemctl = shutil.which("systemctl") or "/bin/systemctl"
    cmd = (["sudo", "-n", systemctl] if sudo else [systemctl]) + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)


# --------------------------------------------------------------------- commands

def cmd_status(_: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    rc_active, active = _systemctl("is-active", SERVICE_NAME)
    _, enabled = _systemctl("is-enabled", SERVICE_NAME)
    cat = _safe(load_catalog, MeasurementCatalog())
    out: dict[str, Any] = {
        "version": __version__,
        "service": {"active": active or "unknown", "enabled": enabled or "unknown"},
        "endpoint": settings.public_url(),
        "runtime": read_status(),
        "tokens": len(TokenStore().list()),
        "password_set": bool(load_password()),
        "catalog": {
            "series": len(cat.series),
            "confirmed": sum(1 for s in cat.series if s.mapping_status == "confirmed"),
            "suspected": sum(1 for s in cat.series if s.mapping_status == "suspected"),
        },
    }

    async def probe() -> dict[str, Any]:
        client = _client(settings, load_password(), timeout=8)
        try:
            ping = await client.ping()
            res = await client.query("SHOW MEASUREMENTS", max_rows=100_000)
            svc = DataService(settings, client)
            names = [r[0] for s in res.series for r in s.values if svc.policy.is_allowed(r[0])]
            mapped = {s.measurement for s in cat.series if s.mapping_status in ("confirmed", "suspected")}
            return {"ok": True, **ping, "measurements": len(names),
                    "mapped_measurements": len([n for n in names if n in mapped]),
                    "unmapped_measurements": len([n for n in names if n not in mapped])}
        except InfluxError as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            await client.aclose()

    out["influx"] = asyncio.run(probe())
    return out


def _safe(fn: Any, default: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def cmd_settings_get(_: dict[str, Any]) -> dict[str, Any]:
    s = load_settings()
    return {"settings": s.model_dump(), "password_set": bool(load_password()), "config_dir": str(config_dir()),
            "endpoint": s.public_url()}


def cmd_settings_set(payload: dict[str, Any]) -> dict[str, Any]:
    settings, _ = _settings_with_overrides(payload)
    for pattern in settings.influx.allowed_measurements + settings.influx.denied_measurements:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise CliError(f"Invalid measurement pattern {pattern!r}: {exc}") from exc
    save_settings(settings)
    if payload.get("clear_password"):
        save_password("")
    elif payload.get("password"):
        save_password(str(payload["password"]))
    return {"settings": settings.model_dump(), "restart_required": True}


def cmd_detect(_: dict[str, Any]) -> dict[str, Any]:
    """Detect a local Stats4Lox/InfluxDB installation without reading any credentials."""
    found: dict[str, Any] = {"stats4lox": False, "sources": []}
    s4l_cfg = _lbhome() / "config" / "plugins" / "stats4lox" / "stats4lox.json"
    if s4l_cfg.is_file():
        try:
            data = json.loads(s4l_cfg.read_text(encoding="utf-8"))
            influx = data.get("influx", {}) if isinstance(data, dict) else {}
            url = str(influx.get("influxurl", ""))
            m = re.match(r"^(https?)://([^/:]+|\[[^\]]+\])(?::(\d+))?", url)
            if m:
                found.update({"scheme": m.group(1), "host": m.group(2).strip("[]"),
                              "port": int(m.group(3) or 8086)})
            if influx.get("influxdatabase"):
                found["database"] = str(influx["influxdatabase"])
            found["stats4lox"] = True
            found["sources"].append(str(s4l_cfg))
        except (OSError, ValueError) as exc:
            found["warning"] = f"Could not parse Stats4Lox config: {exc}"
    cert = _lbhome() / "config" / "plugins" / "stats4lox" / "influxdb" / "influxdb-selfsigned.crt"
    if cert.is_file():
        found["stats4lox_certificate"] = str(cert)
    conf = Path("/etc/influxdb/influxdb.conf")
    if conf.is_file():
        try:
            text = conf.read_text(encoding="utf-8", errors="replace")
            http = text.split("[http]", 1)[1].split("\n[", 1)[0] if "[http]" in text else ""
            if re.search(r"^\s*https-enabled\s*=\s*true", http, re.M):
                found.setdefault("scheme", "https")
            bind = re.search(r'^\s*bind-address\s*=\s*"([^"]*)"', http, re.M)
            if bind and bind.group(1).rsplit(":", 1)[-1].isdigit():
                found.setdefault("port", int(bind.group(1).rsplit(":", 1)[-1]))
            found["sources"].append(str(conf))
        except OSError:
            pass
    try:
        with socket.create_connection(("127.0.0.1", int(found.get("port", 8086))), timeout=2):
            found["port_open"] = True
    except OSError:
        found["port_open"] = False
    found["note"] = "Administrative credentials are never imported. Create a dedicated READ-only user."
    return found


def cmd_test_connection(payload: dict[str, Any]) -> dict[str, Any]:
    settings, password = _settings_with_overrides(payload)

    async def run() -> dict[str, Any]:
        client = _client(settings, password, timeout=15)
        try:
            ping = await client.ping()
            res = await client.query("SHOW MEASUREMENTS", max_rows=100_000)
            count = sum(len(s.values) for s in res.series)
            return {"connected": True, **ping, "database": settings.influx.database, "measurements": count}
        except InfluxError as exc:
            return {"connected": False, "error": str(exc)}
        finally:
            await client.aclose()

    return asyncio.run(run())


def cmd_check_permissions(payload: dict[str, Any]) -> dict[str, Any]:
    settings, password = _settings_with_overrides(payload)
    checks: list[dict[str, Any]] = []

    async def run() -> None:
        client = _client(settings, password, timeout=15)
        try:
            try:
                await client.query("SHOW MEASUREMENTS LIMIT 1")
                checks.append({"check": "read", "ok": True, "detail": f"READ on {settings.influx.database} works"})
            except InfluxError as exc:
                checks.append({"check": "read", "ok": False, "detail": str(exc)})
            svc = DataService(settings, client)
            is_admin = await svc.check_admin()
            checks.append({"check": "not_admin", "ok": is_admin is False,
                           "detail": {True: "User has ADMIN privileges (or InfluxDB authentication is disabled) - "
                                            "NOT acceptable", False: "User is not an admin",
                                      None: "Could not determine"}[is_admin]})
            try:
                res = await client.query("SHOW DATABASES", max_rows=1000)
                dbs = [r[0] for s in res.series for r in s.values]
                others = [d for d in dbs if d != settings.influx.database]
                checks.append({"check": "other_databases", "ok": not others,
                               "detail": f"Visible databases: {dbs}" + (
                                   " - user can see other databases; restrict privileges" if others else "")})
            except InfluxError as exc:
                checks.append({"check": "other_databases", "ok": None, "detail": str(exc)})
            checks.append(await _write_probe(client))
        finally:
            await client.aclose()

    asyncio.run(run())
    return {"checks": checks, "all_ok": all(c["ok"] is not False for c in checks)}


async def _write_probe(client: InfluxClient) -> dict[str, Any]:
    """Send an EMPTY write request: proves missing WRITE privilege (403) without writing any data."""
    try:
        denied = await client.probe_write_denied()
    except InfluxError as exc:
        return {"check": "no_write", "ok": None, "detail": f"Write probe failed: {exc}"}
    if denied is True:
        return {"check": "no_write", "ok": True, "detail": "Write denied (HTTP 403) - user is read-only"}
    if denied is False:
        return {"check": "no_write", "ok": False,
                "detail": "User has WRITE privilege - not acceptable. No data was written (empty request)."}
    return {"check": "no_write", "ok": None, "detail": "Could not determine write privilege"}

def cmd_check_tls(payload: dict[str, Any]) -> dict[str, Any]:
    settings, _ = _settings_with_overrides(payload)
    s = settings.influx
    if s.scheme != "https":
        return {"tls": False, "warning": "Plain HTTP is configured: credentials and data are not encrypted."}
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID, NameOID

    out: dict[str, Any] = {"tls": True, "host": s.host, "port": s.port, "verify_tls": s.verify_tls}
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((s.host, s.port), timeout=10) as sock, \
                ctx.wrap_socket(sock, server_hostname=s.host) as tls:
            der = tls.getpeercert(binary_form=True)
            out["protocol"] = tls.version()
    except OSError as exc:
        return {**out, "ok": False, "error": f"TLS connection failed: {exc}"}
    cert = x509.load_der_x509_certificate(der)
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        names = [str(n.value) for n in san]
    except x509.ExtensionNotFound:
        names = []
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    out["certificate"] = {
        "subject_cn": cn[0].value if cn else None,
        "subject_alt_names": names,
        "issuer": cert.issuer.rfc4514_string(),
        "self_signed": cert.issuer == cert.subject,
        "not_before": cert.not_valid_before_utc.isoformat(),
        "not_after": cert.not_valid_after_utc.isoformat(),
        "expired": cert.not_valid_after_utc < datetime.now(UTC),
    }
    if not s.verify_tls:
        out.update(ok=False, verified=False, warning="Certificate verification is DISABLED (insecure).")
        return out
    try:
        from .influx import build_ssl_context, hostname_check_enabled

        ca = settings.resolved_ca_file()
        vctx = build_ssl_context(s, ca)
        assert isinstance(vctx, ssl.SSLContext)
        with socket.create_connection((s.host, s.port), timeout=10) as sock, \
                vctx.wrap_socket(sock, server_hostname=s.host):
            pass
        pinned = not hostname_check_enabled(s, ca)
        out.update(ok=True, verified=True, hostname_checked=not pinned)
        if pinned:
            out["note"] = ("The certificate contains no host name; it is pinned (only this exact certificate is "
                           "trusted) and the host name comparison is skipped.")
    except (OSError, InfluxError) as exc:
        hint = ""
        if not names and not cn:
            hint = (" The certificate contains no host name (typical for Stats4Lox). Use 'Use Stats4Lox "
                    "certificate' or upload it as CA certificate; it is then pinned.")
        elif names and s.host not in names and s.host != (cn[0].value if cn else None):
            hint = f" The certificate is issued for {names or [cn[0].value if cn else '?']}; use one of these as host."
        elif out["certificate"]["self_signed"]:
            hint = " Self-signed certificate: import it as CA certificate."
        out.update(ok=False, verified=False, error=f"Verification failed: {exc}.{hint}")
    return out


def cmd_ca_upload(payload: dict[str, Any]) -> dict[str, Any]:
    from cryptography import x509

    pem = payload.get("pem")
    if payload.get("from_stats4lox"):
        src = _lbhome() / "config" / "plugins" / "stats4lox" / "influxdb" / "influxdb-selfsigned.crt"
        if not src.is_file():
            raise CliError("Stats4Lox certificate not found")
        pem = src.read_text(encoding="utf-8")
    if not pem or "BEGIN CERTIFICATE" not in pem:
        raise CliError("Please provide a PEM encoded certificate")
    if "PRIVATE KEY" in pem:
        raise CliError("The file contains a private key. Only upload the certificate!")
    certs = x509.load_pem_x509_certificates(pem.encode())
    atomic_write(config_dir() / "ca.crt", pem if pem.endswith("\n") else pem + "\n", mode=0o644)
    settings = load_settings()
    settings.influx.ca_file = "ca.crt"
    save_settings(settings)
    from .influx import pinned_certificate_without_names

    pinned = pinned_certificate_without_names(config_dir() / "ca.crt")
    return {"certificates": [c.subject.rfc4514_string() for c in certs], "ca_file": "ca.crt", "pinned": pinned}


def cmd_ca_remove(_: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    settings.influx.ca_file = ""
    save_settings(settings)
    try:
        (config_dir() / "ca.crt").unlink()
    except FileNotFoundError:
        pass
    return {"removed": True}


def cmd_test_mcp(payload: dict[str, Any]) -> dict[str, Any]:
    import httpx2

    settings = load_settings()
    results: list[dict[str, Any]] = []
    local = f"http://127.0.0.1:{settings.mcp.port}"
    try:
        r = httpx2.get(local + "/healthz", timeout=5, trust_env=False)
        results.append({"check": "service_local", "ok": r.status_code == 200, "detail": f"HTTP {r.status_code}"})
    except httpx2.HTTPError as exc:
        results.append({"check": "service_local", "ok": False, "detail": f"Service not reachable: {exc}"})
    proxy_url = payload.get("url") or f"https://localhost{settings.mcp.public_path}"
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "influxdbmcp-diagnostics", "version": __version__}}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    try:
        # Local diagnostic request to this LoxBerry's own Apache; its certificate is usually self-signed.
        r = httpx2.post(proxy_url, json=body, headers=headers, timeout=10, verify=False, trust_env=False)
        ok = r.status_code == 401 and "bearer" in r.headers.get("www-authenticate", "").lower()
        results.append({"check": "proxy_auth_enforced", "ok": ok,
                        "detail": f"Unauthenticated request -> HTTP {r.status_code} (expected 401)"})
    except httpx2.HTTPError as exc:
        results.append({"check": "proxy_auth_enforced", "ok": False, "detail": f"Apache proxy not reachable: {exc}"})
    token = payload.get("token")
    if token:
        try:
            h = {**headers, "Authorization": f"Bearer {token}"}
            r = httpx2.post(proxy_url, json=body, headers=h, timeout=15, verify=False, trust_env=False)
            ok = r.status_code == 200
            detail = f"initialize -> HTTP {r.status_code}"
            if ok:
                h["MCP-Protocol-Version"] = "2025-06-18"
                r2 = httpx2.post(proxy_url, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                                 headers=h, timeout=15, verify=False, trust_env=False)
                tools = r2.json().get("result", {}).get("tools", []) if r2.status_code == 200 else []
                ok = bool(tools)
                detail += f", tools/list -> HTTP {r2.status_code}, {len(tools)} tools"
            else:
                detail += ": " + r.text[:200]
            results.append({"check": "mcp_with_token", "ok": ok, "detail": detail})
        except (httpx2.HTTPError, ValueError) as exc:
            results.append({"check": "mcp_with_token", "ok": False, "detail": str(exc)})
    return {"checks": results, "endpoint": settings.public_url()}


def cmd_token_list(_: dict[str, Any]) -> dict[str, Any]:
    runtime = read_status().get("auth_last_used", {})
    return {"tokens": [{"id": t.id, "name": t.name, "created": t.created, "prefix": t.prefix,
                        "last_used": runtime.get(t.name)} for t in TokenStore().list()]}


def cmd_token_create(payload: dict[str, Any]) -> dict[str, Any]:
    token, info = TokenStore().create(str(payload.get("name", "client")))
    return {"token": token, "id": info.id, "name": info.name,
            "note": "The token is shown only once. Store it in your MCP client configuration."}


def cmd_token_revoke(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("all"):
        return {"revoked": TokenStore().revoke_all()}
    if not TokenStore().revoke(str(payload.get("id", ""))):
        raise CliError("Token not found")
    return {"revoked": 1}


def cmd_client_config(payload: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    url = payload.get("url") or settings.public_url()
    token = payload.get("token") or "${input:influxdbmcp-token}"
    vscode = {
        "inputs": [{"type": "promptString", "id": "influxdbmcp-token", "description": "InfluxDB MCP token",
                    "password": True}],
        "servers": {"loxberry-influxdb": {"type": "http", "url": url,
                                          "headers": {"Authorization": f"Bearer {token}"}}},
    }
    claude_json = {"mcpServers": {"loxberry-influxdb": {"type": "http", "url": url,
                                                        "headers": {"Authorization": "Bearer ${INFLUXDBMCP_TOKEN}"}}}}
    return {
        "url": url,
        "vscode_mcp_json": json.dumps(vscode, indent=2),
        "claude_code_cli": (f"claude mcp add --transport http loxberry-influxdb {url} "
                            "--header \"Authorization: Bearer $INFLUXDBMCP_TOKEN\""),
        "claude_code_mcp_json": json.dumps(claude_json, indent=2),
        "generic_mcp_json": json.dumps(claude_json, indent=2),
        "notes": ("If your LoxBerry uses a self-signed certificate, the client machine must trust it (e.g. "
                  "NODE_EXTRA_CA_CERTS for Node based clients). Never commit tokens to repositories."),
    }


def _with_service(fn: Any) -> Any:
    settings = load_settings()

    async def run() -> Any:
        client = _client(settings, load_password())
        try:
            return await fn(DataService(settings, client))
        finally:
            await client.aclose()

    return asyncio.run(run())


def cmd_scan(payload: dict[str, Any]) -> dict[str, Any]:
    building = _safe(load_building, Building())
    cat = load_catalog()

    async def run(svc: DataService) -> list[dict[str, Any]]:
        return await svc.scan_series(int(payload.get("sample_days", 30)))

    inventory = _with_service(run)
    by_key = {s.key(): s for s in cat.series}
    by_meas: dict[str, list[SeriesMeta]] = {}
    for s in cat.series:
        by_meas.setdefault(s.measurement, []).append(s)
    items = []
    for row in inventory:
        meta = by_key.get(row["key"]) or next((m for m in by_meas.get(row["measurement"], []) if not m.field), None)
        sugg = suggest_for_series(row["measurement"], row["field"], row["type"], row["tags"], row["sample"], building)
        items.append({**row, "meta": meta.model_dump() if meta else None, "suggestion": sugg})
    known = {r["key"] for r in inventory}
    orphans = [s.model_dump() for s in cat.series if s.key() not in known and not any(
        r["measurement"] == s.measurement for r in inventory)]
    return {"series": items, "orphaned_metadata": orphans, "scanned_at": datetime.now(UTC).isoformat()}


def cmd_catalog_get(_: dict[str, Any]) -> dict[str, Any]:
    return {"catalog": load_catalog().model_dump(), "semantic_types": SEMANTIC_TYPES, "categories": CATEGORIES}


def cmd_catalog_save(payload: dict[str, Any]) -> dict[str, Any]:
    cat = load_catalog()
    items = payload.get("series") or ([payload["meta"]] if payload.get("meta") else [])
    if not items:
        raise CliError("No series metadata given")
    saved = []
    for item in items:
        old_id = item.pop("_old_id", None)
        meta = SeriesMeta.model_validate(item)
        if old_id and old_id != meta.id:
            cat.remove(old_id)
        cat.upsert(meta)
        saved.append(meta.id)
    save_catalog(cat)
    return {"saved": saved}


def cmd_catalog_delete(payload: dict[str, Any]) -> dict[str, Any]:
    cat = load_catalog()
    ids = payload.get("ids") or [payload.get("id")]
    removed = [i for i in ids if i and cat.remove(i)]
    save_catalog(cat)
    return {"removed": removed}


def cmd_catalog_set_status(payload: dict[str, Any]) -> dict[str, Any]:
    status = payload.get("status")
    if status not in ("confirmed", "suspected", "unknown"):
        raise CliError("Invalid status")
    cat = load_catalog()
    changed = []
    for s in cat.series:
        if s.id in (payload.get("ids") or []):
            s.mapping_status = status
            changed.append(s.id)
    save_catalog(cat)
    return {"changed": changed}


def cmd_catalog_apply_suggestions(payload: dict[str, Any]) -> dict[str, Any]:
    """Store selected suggestions as 'suspected' metadata (never 'confirmed')."""
    cat = load_catalog()
    added = []
    for s in payload.get("suggestions", []):
        meta = suggestion_to_meta(s)
        if cat.get(meta.id) and not payload.get("overwrite"):
            continue
        cat.upsert(meta)
        added.append(meta.id)
    save_catalog(cat)
    return {"added": added}


def cmd_catalog_export(payload: dict[str, Any]) -> dict[str, Any]:
    fmt = payload.get("format", "yaml")
    return {"format": fmt, "content": export_document(load_catalog(), fmt)}


def cmd_catalog_import(payload: dict[str, Any]) -> dict[str, Any]:
    cat = import_catalog(str(payload.get("text", "")), payload.get("format", "auto"),
                         merge=bool(payload.get("merge", True)), existing=load_catalog())
    save_catalog(cat)
    return {"series": len(cat.series)}


def cmd_sample_values(payload: dict[str, Any]) -> dict[str, Any]:
    async def run(svc: DataService) -> Any:
        return await svc.get_time_series(payload["measurement"], payload.get("field"), payload.get("start", "-24h"),
                                         None, None, int(payload.get("limit", 20)), "desc")
    return _with_service(run)


def cmd_building_get(_: dict[str, Any]) -> dict[str, Any]:
    return {"building": load_building().model_dump()}


def cmd_building_save(payload: dict[str, Any]) -> dict[str, Any]:
    b = Building.model_validate(payload.get("building", {}))
    ids = [r.id for r in b.rooms] + [f.id for f in b.floors] + [s.id for s in b.systems]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise CliError(f"Duplicate ids: {sorted(dupes)}")
    save_building(b)
    return {"saved": True}


def cmd_building_export(payload: dict[str, Any]) -> dict[str, Any]:
    fmt = payload.get("format", "yaml")
    return {"format": fmt, "content": export_document(load_building(), fmt)}


def cmd_building_import(payload: dict[str, Any]) -> dict[str, Any]:
    b = import_building(str(payload.get("text", "")), payload.get("format", "auto"))
    save_building(b)
    return {"rooms": len(b.rooms), "systems": len(b.systems)}


def cmd_logs(payload: dict[str, Any]) -> dict[str, Any]:
    n = max(10, min(int(payload.get("lines", 200)), 2000))
    path = log_dir() / "service.log"
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = list(deque(fh, maxlen=n))
    except FileNotFoundError:
        lines = []
    return {"file": str(path), "lines": [ln.rstrip("\n") for ln in lines]}


def cmd_service(payload: dict[str, Any]) -> dict[str, Any]:
    action = payload.get("action")
    if action not in ("start", "stop", "restart", "enable", "disable"):
        raise CliError("Invalid action")
    args = [action, SERVICE_NAME] if action not in ("enable", "disable") else [action, "--now", SERVICE_NAME]
    rc, out = _systemctl(*args, sudo=True)
    if action in ("enable", "disable"):
        settings = load_settings()
        settings.mcp.enabled = action == "enable"
        save_settings(settings)
    if rc != 0:
        raise CliError(f"systemctl {action} failed: {out[:300]}")
    return {"action": action, "output": out}


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .logsetup import setup_logging
    from .server import create_app
    from .status import StatusTracker

    settings = load_settings()
    setup_logging(settings.logging)
    if not settings.mcp.enabled:
        log.warning("MCP service is disabled in the settings - exiting")
        return 0
    if not load_password():
        log.warning("No InfluxDB password configured yet")
    if settings.influx.scheme == "https" and not settings.influx.verify_tls:
        log.warning("TLS certificate verification for InfluxDB is DISABLED (insecure)")
    elif settings.influx.scheme == "https":
        from .influx import hostname_check_enabled

        ca = settings.resolved_ca_file()
        try:
            if not hostname_check_enabled(settings.influx, ca):
                log.info("InfluxDB TLS: certificate %s is pinned; host name comparison skipped", ca)
        except InfluxError as exc:
            log.error("TLS configuration error: %s", exc)
    status = StatusTracker()
    status.flush(force=True)
    app, _service = create_app(settings, status=status)
    log.info("Starting InfluxDB MCP %s on 127.0.0.1:%d (database %s at %s)", __version__, settings.mcp.port,
             settings.influx.database, settings.influx.base_url)
    try:
        uvicorn.run(app, host=args.host or "127.0.0.1", port=args.port or settings.mcp.port, log_config=None,
                    access_log=False, proxy_headers=False, server_header=False, timeout_graceful_shutdown=5)
    finally:
        status.flush(force=True)
        log.info("InfluxDB MCP stopped")
    return 0


COMMANDS = {
    "status": cmd_status,
    "settings-get": cmd_settings_get,
    "settings-set": cmd_settings_set,
    "detect": cmd_detect,
    "test-connection": cmd_test_connection,
    "check-permissions": cmd_check_permissions,
    "check-tls": cmd_check_tls,
    "ca-upload": cmd_ca_upload,
    "ca-remove": cmd_ca_remove,
    "test-mcp": cmd_test_mcp,
    "token-list": cmd_token_list,
    "token-create": cmd_token_create,
    "token-revoke": cmd_token_revoke,
    "client-config": cmd_client_config,
    "scan": cmd_scan,
    "catalog-get": cmd_catalog_get,
    "catalog-save": cmd_catalog_save,
    "catalog-delete": cmd_catalog_delete,
    "catalog-set-status": cmd_catalog_set_status,
    "catalog-apply-suggestions": cmd_catalog_apply_suggestions,
    "catalog-export": cmd_catalog_export,
    "catalog-import": cmd_catalog_import,
    "sample-values": cmd_sample_values,
    "building-get": cmd_building_get,
    "building-save": cmd_building_save,
    "building-export": cmd_building_export,
    "building-import": cmd_building_import,
    "logs": cmd_logs,
    "service": cmd_service,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="influxdbmcp", description="LoxBerry InfluxDB MCP")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run the MCP service")
    serve.add_argument("--host", default=None, help=argparse.SUPPRESS)
    serve.add_argument("--port", type=int, default=None)
    sub.add_parser("version")
    for name in COMMANDS:
        sub.add_parser(name)
    args = parser.parse_args(argv)
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "version":
        print(__version__)
        return 0
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    os.umask(0o027)
    try:
        payload = _stdin_json()
        result = COMMANDS[args.command](payload)
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, default=str))
        return 0
    except (CliError, ToolError, InfluxError, ValueError, KeyError, OSError) as exc:
        msg = str(exc)
        if isinstance(exc, KeyError):
            msg = f"Missing parameter: {exc}"
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
        return 1
