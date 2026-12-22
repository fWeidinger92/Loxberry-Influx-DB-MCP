"""Minimal async InfluxDB 1.x HTTP client (read-only).

Queries are only sent via ``GET /query``. Note: InfluxDB 1.x (verified with 1.12.4) still
*executes* write/admin statements sent via GET and merely returns a deprecation warning,
so GET is not a security boundary. Read-only access is enforced by the InfluxQL validator
and by the database permissions, which :meth:`InfluxClient.probe_write_denied` and the
admin check verify before any tool is served.
"""

from __future__ import annotations

import json
import logging
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import httpx2

from .config import InfluxSettings

log = logging.getLogger("influxdbmcp.influx")


class InfluxError(Exception):
    """Base class for InfluxDB errors. Messages never contain credentials."""


class InfluxConnectionError(InfluxError):
    pass


class InfluxAuthError(InfluxError):
    pass


class InfluxQueryError(InfluxError):
    pass


class InfluxTimeoutError(InfluxError):
    pass


@dataclass
class Series:
    name: str
    tags: dict[str, str]
    columns: list[str]
    values: list[list[Any]]
    statement_id: int = 0

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=False)) for row in self.values]


@dataclass
class QueryResult:
    series: list[Series] = field(default_factory=list)
    truncated: bool = False
    row_count: int = 0
    duration_ms: float = 0.0
    messages: list[str] = field(default_factory=list)

    def first(self) -> Series | None:
        return self.series[0] if self.series else None


def pinned_certificate_without_names(ca_path: Path) -> bool:
    """True if the CA file is exactly one self-signed certificate that names no host (no CN, no SAN).

    Stats4Lox creates such a certificate (subject only C/ST/L/O). Hostname verification can never
    succeed for it, but trusting exactly this certificate is equivalent to certificate pinning:
    only a server holding its private key passes the chain verification.
    """
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID, NameOID

    try:
        certs = x509.load_pem_x509_certificates(ca_path.read_bytes())
    except (OSError, ValueError):
        return False
    if len(certs) != 1:
        return False
    cert = certs[0]
    if cert.issuer != cert.subject or cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME):
        return False
    try:
        cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
        return False
    except x509.ExtensionNotFound:
        return True


def hostname_check_enabled(settings: InfluxSettings, ca_path: Path | None) -> bool:
    mode = settings.tls_hostname_check
    if mode == "on":
        return True
    if mode == "off":
        if ca_path is None:
            raise InfluxConnectionError("Hostname verification may only be disabled together with a pinned CA "
                                        "certificate (database settings > CA certificate).")
        return False
    return not (ca_path is not None and ca_path.is_file() and pinned_certificate_without_names(ca_path))


def build_ssl_context(settings: InfluxSettings, ca_path: Path | None) -> ssl.SSLContext | bool:
    if settings.scheme != "https":
        return True
    if not settings.verify_tls:
        return False
    if ca_path is not None:
        if not ca_path.is_file():
            raise InfluxConnectionError(f"CA certificate file not found: {ca_path}")
        ctx = ssl.create_default_context(cafile=str(ca_path))
        if not hostname_check_enabled(settings, ca_path):
            # Chain verification against the single pinned certificate stays active (CERT_REQUIRED).
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx
    return ssl.create_default_context()


def _describe_transport_error(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    cause = exc.__cause__ or exc.__context__
    chain = f"{text} {cause!s}" if cause and str(cause) not in text else text
    if "CERTIFICATE_VERIFY_FAILED" in chain or "certificate verify failed" in chain:
        if "Hostname mismatch" in chain or "doesn't match" in chain or "IP address mismatch" in chain:
            return ("TLS certificate does not match the configured host name. Use a host name contained in the "
                    "certificate (see Diagnostics > TLS check). If the certificate contains no host name at all "
                    "(e.g. the Stats4Lox certificate), upload it as CA certificate: it is then pinned and the "
                    "host name check is skipped automatically. Details: " + chain[:300])
        return ("TLS certificate verification failed. Configure the CA certificate (e.g. the Stats4Lox "
                "self-signed certificate) in the database settings. Details: " + chain[:300])
    if "WRONG_VERSION_NUMBER" in chain or "wrong version number" in chain:
        return "TLS handshake failed: the server probably speaks plain HTTP. Check the protocol setting."
    if "Connection refused" in chain or "ConnectError" in chain or "[Errno 111]" in chain:
        return "Connection refused: InfluxDB is not reachable at the configured host and port."
    return "Connection error: " + chain[:300]


class InfluxClient:
    def __init__(
        self,
        settings: InfluxSettings,
        password: str,
        ca_path: Path | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._password = password
        self._client = httpx2.AsyncClient(
            base_url=settings.base_url,
            verify=build_ssl_context(settings, ca_path) if transport is None else True,
            timeout=httpx2.Timeout(settings.timeout_seconds, connect=min(10.0, settings.timeout_seconds)),
            auth=httpx2.BasicAuth(settings.username, password) if settings.username else None,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": "loxberry-influxdbmcp", "Accept": "application/json"},
        )
        self._sem = anyio.Semaphore(settings.max_concurrent_queries)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> InfluxClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def ping(self) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            resp = await self._client.get("/ping")
        except httpx2.TimeoutException as exc:
            raise InfluxTimeoutError("Timeout while connecting to InfluxDB") from exc
        except httpx2.TransportError as exc:
            raise InfluxConnectionError(_describe_transport_error(exc)) from exc
        if resp.status_code in (401, 403):
            if not self._password:
                raise InfluxAuthError("InfluxDB requires a login (also for /ping), but no password is configured. "
                                      "Enter the password of the read-only user in the database settings.")
            raise InfluxAuthError(
                f"InfluxDB rejected the login of user '{self.settings.username}' (HTTP {resp.status_code}). Check user "
                "name and password and make sure the user exists (CREATE USER ... / GRANT READ ON ... TO ...).")
        if resp.status_code not in (200, 204):
            raise InfluxConnectionError(f"Unexpected response from /ping: HTTP {resp.status_code}")
        return {
            "version": resp.headers.get("X-Influxdb-Version", "unknown"),
            "build": resp.headers.get("X-Influxdb-Build", ""),
            "latency_ms": round((time.perf_counter() - start) * 1000, 1),
        }

    async def probe_write_denied(self) -> bool | None:
        """Check that the user has no WRITE privilege by sending an EMPTY write request.

        The body is empty, so no data can be written even if the user had write access.
        Returns True if writing is denied (HTTP 403), False if it would be allowed, None if unknown.
        """
        try:
            resp = await self._client.post("/write", params={"db": self.settings.database}, content=b"")
        except httpx2.TimeoutException:
            return None
        except httpx2.TransportError as exc:
            raise InfluxConnectionError(_describe_transport_error(exc)) from exc
        if resp.status_code == 403:
            return True
        if resp.status_code in (204, 400):
            return False
        return None

    async def query(
        self,
        q: str,
        *,
        max_rows: int | None = None,
        epoch: str | None = "ms",
        database: str | None = None,
    ) -> QueryResult:
        """Run a (pre-validated) read-only query via GET with streaming row limit."""
        max_rows = max_rows or self.settings.max_rows
        params = {"db": database or self.settings.database, "q": q, "chunked": "true",
                  "chunk_size": str(min(max(max_rows, 100), 10000))}
        if epoch:
            params["epoch"] = epoch
        result = QueryResult()
        index: dict[tuple, Series] = {}
        start = time.perf_counter()
        async with self._sem:
            try:
                with anyio.fail_after(self.settings.timeout_seconds):
                    async with self._client.stream("GET", "/query", params=params) as resp:
                        if resp.status_code == 401:
                            raise InfluxAuthError(
                                f"InfluxDB rejected the login of user '{self.settings.username}' (HTTP 401). Check "
                                "user name and password.")
                        if resp.status_code == 403:
                            raise InfluxAuthError("InfluxDB denied access (insufficient privileges)")
                        if resp.status_code >= 400:
                            body = (await resp.aread()).decode("utf-8", "replace")
                            raise InfluxQueryError(_extract_error(body) or f"HTTP {resp.status_code}")
                        async for line in resp.aiter_lines():
                            if not line.strip():
                                continue
                            if self._consume_chunk(line, result, index, max_rows):
                                result.truncated = True
                                break
            except TimeoutError as exc:
                raise InfluxTimeoutError(
                    f"Query exceeded the time limit of {self.settings.timeout_seconds:g}s. "
                    "Narrow the time range, use aggregation or a larger GROUP BY interval."
                ) from exc
            except httpx2.TimeoutException as exc:
                raise InfluxTimeoutError("Timeout while waiting for InfluxDB") from exc
            except httpx2.TransportError as exc:
                raise InfluxConnectionError(_describe_transport_error(exc)) from exc
            finally:
                result.duration_ms = round((time.perf_counter() - start) * 1000, 1)
        return result

    @staticmethod
    def _consume_chunk(line: str, result: QueryResult, index: dict, max_rows: int) -> bool:
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise InfluxQueryError("Invalid response from InfluxDB") from exc
        if "error" in data:
            raise InfluxQueryError(str(data["error"]))
        for stmt in data.get("results", []):
            if "error" in stmt:
                raise InfluxQueryError(str(stmt["error"]))
            for msg in stmt.get("messages", []) or []:
                result.messages.append(str(msg.get("text", msg)))
            for s in stmt.get("series", []) or []:
                sid = int(stmt.get("statement_id", 0))
                key = (sid, s.get("name", ""), tuple(sorted((s.get("tags") or {}).items())), tuple(s.get("columns", [])))
                series = index.get(key)
                if series is None:
                    series = Series(s.get("name", ""), dict(s.get("tags") or {}), list(s.get("columns", [])), [], sid)
                    index[key] = series
                    result.series.append(series)
                values = s.get("values", []) or []
                room = max_rows - result.row_count
                if len(values) > room:
                    series.values.extend(values[:room])
                    result.row_count += room
                    return True
                series.values.extend(values)
                result.row_count += len(values)
        return False


def _extract_error(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:300]
    if isinstance(data, dict):
        if "error" in data:
            return str(data["error"])
        for stmt in data.get("results", []):
            if "error" in stmt:
                return str(stmt["error"])
    return body.strip()[:300]
