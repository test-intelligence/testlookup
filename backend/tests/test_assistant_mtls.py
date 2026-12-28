"""Local ephemeral PKI. No real credentials, DNS resolution or background listener."""

import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path

import pytest
from app.core.assistant_mtls import Denied, Trust, Workload, context, fingerprint, peer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID as EKU

URI = "spiffe://lab.invalid/assistant/mcp"
HOST = "bridge.invalid"


@pytest.fixture(scope="module")
def pki():
    with TemporaryDirectory() as temp:

        def issue(name, root=None, usage=None, names=(), expired=False):
            private = ec.generate_private_key(ec.SECP256R1())
            ca = root is None
            now = datetime.now(timezone.utc)
            dn = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
            signer = private if ca else root[0]
            builder = (
                x509.CertificateBuilder()
                .subject_name(dn)
                .issuer_name(dn if ca else root[1].subject)
                .serial_number(x509.random_serial_number())
                .public_key(private.public_key())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(minutes=-1 if expired else 20))
                .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), True)
                .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, None, None), True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(private.public_key()), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), False)
            )
            if not ca:
                builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), False)
                if names:
                    builder = builder.add_extension(x509.SubjectAlternativeName(names), False)
            cert = builder.sign(signer, hashes.SHA256())
            path = Path(temp) / name
            path.write_bytes(cert.public_bytes(ser.Encoding.PEM))
            if not ca:
                path.with_suffix(".key").write_bytes(
                    private.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
                )
            return private, cert

        ca = issue("ca")
        other = issue("other")
        issue("server", ca, EKU.SERVER_AUTH, [x509.DNSName(HOST)])
        issue("api", ca, EKU.SERVER_AUTH, [x509.DNSName("api.invalid")])
        uri = x509.UniformResourceIdentifier(URI)
        alt = x509.UniformResourceIdentifier(URI + "-alt")
        pins = {}
        for name in (
            "good",
            "replacement",
            "other_ca",
            "expired",
            "wrong_usage",
            "alias",
            "multiple",
            "missing",
        ):
            names = {"multiple": [uri, alt], "missing": [], "alias": [alt]}.get(name, [uri])
            _, cert = issue(
                name,
                other if name == "other_ca" else ca,
                EKU.SERVER_AUTH if name == "wrong_usage" else EKU.CLIENT_AUTH,
                names,
                name == "expired",
            )
            pins[name] = fingerprint(cert.public_bytes(ser.Encoding.DER))
        yield Path(temp), pins


@pytest.mark.parametrize(
    "case",
    [
        "good",
        "replacement",
        "rotated",
        "other_ca",
        "expired",
        "wrong_usage",
        "alias",
        "multiple",
        "missing",
        "anonymous",
        "wrong_host",
        "wrong_server_ca",
        "disabled",
        "offline",
        "http2",
        "tls12",
        "headers",
    ],
)
def test_workload(pki, case):
    root, pins = pki
    name = "replacement" if case == "rotated" else case if case in pins else "good"
    pin = pins["good"] if case == "replacement" else pins[name]
    policy = Trust(frozenset({Workload(URI, pin)}), case != "disabled", case == "offline")
    server = context(ca=root / "ca", cert=root / "server", key=root / "server.key", server=True)
    if case == "headers":
        with pytest.raises(Denied):
            peer({"x-forwarded-client-cert": pin}, policy)
        return
    if case == "anonymous":
        client = ssl.create_default_context(cafile=root / "ca")
        client.minimum_version = ssl.TLSVersion.TLSv1_3
        client.set_alpn_protocols(["http/1.1"])
    else:
        client = context(
            ca=root / ("other" if case == "wrong_server_ca" else "ca"),
            cert=root / name,
            key=root / (name + ".key"),
            server=False,
        )
    if case == "http2":
        client.set_alpn_protocols(["h2"])
    if case == "tls12":
        client.minimum_version = client.maximum_version = ssl.TLSVersion.TLSv1_2
    assert client.check_hostname and server.verify_mode == ssl.CERT_REQUIRED

    def handle(listener):
        raw, _ = listener.accept()
        with raw:
            raw.settimeout(4)
            try:
                with server.wrap_socket(raw, server_side=True) as tls:
                    identity = peer(tls, policy)
                    assert identity == Workload(URI, pin)
                    with pytest.raises(Denied):
                        peer(tls, replace(policy, allowed=frozenset()))
                    tls.sendall(b"ok")
                    return "allowed"
            except Denied:
                return "policy"
            except (ssl.SSLError, ConnectionResetError):
                return "tls"

    received = False
    with socket.socket() as listener, ThreadPoolExecutor(1) as pool:
        listener.settimeout(5)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        result = pool.submit(handle, listener)
        with socket.create_connection(listener.getsockname(), timeout=4) as raw:
            try:
                with client.wrap_socket(
                    raw, server_hostname="other.invalid" if case == "wrong_host" else HOST
                ) as tls:
                    with pytest.raises(Denied):
                        peer(tls, policy)
                    received = tls.recv(2) == b"ok"
            except (ssl.SSLError, ConnectionResetError):
                # A rejected handshake must not deliver application data.
                received = False
        expected = (
            "allowed"
            if case in ("good", "rotated")
            else "policy"
            if case in ("replacement", "alias", "multiple", "missing", "disabled", "offline", "http2")
            else "tls"
        )
        assert result.result(timeout=6) == expected
        assert received == (expected == "allowed")
