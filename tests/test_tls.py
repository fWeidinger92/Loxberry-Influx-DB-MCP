"""TLS verification against a real local HTTPS server, incl. Stats4Lox-style certificates without host names."""

from __future__ import annotations

import datetime as dt
import http.server
import ssl
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from influxdbmcp.config import InfluxSettings
from influxdbmcp.influx import (
    InfluxClient,
    InfluxConnectionError,
    hostname_check_enabled,
    pinned_certificate_without_names,
)

from .conftest import free_port

# Subject used by Stats4Lox (postroot.sh: -subj "/C=DE/ST=Austria/L=Kollerschlag/O=LoxBerry"): no CN, no SAN.
STATS4LOX_SUBJECT = x509.Name([
    x509.NameAttribute(NameOID.COUNTRY_NAME, "DE"),
    x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "Austria"),
    x509.NameAttribute(NameOID.LOCALITY_NAME, "Kollerschlag"),
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LoxBerry"),
])


def make_cert(tmp: Path, name: str, subject: x509.Name, san: list[str] | None = None) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
               .not_valid_after(now + dt.timedelta(days=30))
               # like 'openssl req -x509' with the default v3_ca section
               .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))
    if san:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in san]), critical=False)
    cert = builder.sign(key, hashes.SHA256())
    crt, keyf = tmp / f"{name}.crt", tmp / f"{name}.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyf.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    return crt, keyf


class _Ping(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(204)
        self.send_header("X-Influxdb-Version", "1.12.4")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def tls_server(tmp_path):
    servers = []

    def start(crt: Path, key: Path) -> int:
        port = free_port()
        srv = http.server.HTTPServer(("127.0.0.1", port), _Ping)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return port

    yield start
    for s in servers:
        s.shutdown()


def settings_for(port: int, mode: str = "auto") -> InfluxSettings:
    return InfluxSettings(host="localhost", port=port, scheme="https", tls_hostname_check=mode)


async def test_stats4lox_certificate_is_pinned_and_works(tmp_path, tls_server):
    crt, key = make_cert(tmp_path, "s4l", STATS4LOX_SUBJECT)
    assert pinned_certificate_without_names(crt)
    port = tls_server(crt, key)
    s = settings_for(port)
    assert hostname_check_enabled(s, crt) is False
    async with InfluxClient(s, "pw", crt) as c:
        assert (await c.ping())["version"] == "1.12.4"


async def test_pinning_rejects_other_certificate_with_same_subject(tmp_path, tls_server):
    """An attacker generating a certificate with the identical subject must not be accepted."""
    real, _ = make_cert(tmp_path, "real", STATS4LOX_SUBJECT)
    fake, fake_key = make_cert(tmp_path, "fake", STATS4LOX_SUBJECT)
    port = tls_server(fake, fake_key)
    async with InfluxClient(settings_for(port), "pw", real) as c:
        with pytest.raises(InfluxConnectionError, match="verification failed"):
            await c.ping()


async def test_forcing_hostname_check_fails_for_nameless_certificate(tmp_path, tls_server):
    crt, key = make_cert(tmp_path, "s4l", STATS4LOX_SUBJECT)
    port = tls_server(crt, key)
    async with InfluxClient(settings_for(port, "on"), "pw", crt) as c:
        with pytest.raises(InfluxConnectionError, match="does not match"):
            await c.ping()


async def test_named_certificate_keeps_hostname_check(tmp_path, tls_server):
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "loxberry")])
    crt, key = make_cert(tmp_path, "named", subject, san=["loxberry"])
    assert not pinned_certificate_without_names(crt)
    port = tls_server(crt, key)
    s = settings_for(port)
    assert hostname_check_enabled(s, crt) is True
    async with InfluxClient(s, "pw", crt) as c:  # host 'localhost' is not in the certificate
        with pytest.raises(InfluxConnectionError, match="does not match"):
            await c.ping()


def test_hostname_check_off_requires_ca(tmp_path):
    with pytest.raises(InfluxConnectionError, match="pinned CA"):
        hostname_check_enabled(settings_for(1, "off"), None)


def test_ca_bundle_with_several_certificates_is_not_pinned(tmp_path):
    a, _ = make_cert(tmp_path, "a", STATS4LOX_SUBJECT)
    b, _ = make_cert(tmp_path, "b", STATS4LOX_SUBJECT)
    bundle = tmp_path / "bundle.crt"
    bundle.write_bytes(a.read_bytes() + b.read_bytes())
    assert not pinned_certificate_without_names(bundle)
