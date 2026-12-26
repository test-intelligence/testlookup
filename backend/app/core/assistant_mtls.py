"""Private listener transport primitives only. No routes or default authority.

Call peer() on the actual accepted TLS stream at admission and before delivery.
Transport state never comes from HTTP headers or a forwarded identity.
"""

import re
import ssl
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from time import time

from app.services.assistant_grants import Denied


@dataclass(frozen=True, slots=True)
class Workload:
    uri: str
    thumbprint: str


@dataclass(frozen=True, slots=True)
class Trust:
    allowed: frozenset[Workload]
    enabled: bool = False
    offline: bool = True


def context(*, ca, cert, key, server):
    """Explicit trust roots only. Dedicated CA and distinct keys per plane."""
    if type(server) is not bool:
        raise Denied
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.verify_flags |= ssl.VERIFY_X509_STRICT
    ctx.load_verify_locations(cafile=ca)
    ctx.load_cert_chain(cert, key)
    ctx.set_alpn_protocols(["http/1.1"])
    if server:
        ctx.num_tickets = 0
    else:
        ctx.check_hostname = True
        ctx.hostname_checks_common_name = False
    return ctx


def fingerprint(der):
    return urlsafe_b64encode(sha256(der).digest()).decode("ascii").rstrip("=")


def peer(stream, trust):
    """Exact workload URI and current leaf pin. No ambient or resumed trust."""
    if (
        type(trust) is not Trust
        or trust.enabled is not True
        or trust.offline is not False
        or type(trust.allowed) is not frozenset
        or not trust.allowed
        or any(type(w) is not Workload for w in trust.allowed)
        or type(stream) not in (ssl.SSLObject, ssl.SSLSocket)
        or not stream.server_side
        or stream.context.verify_mode != ssl.CERT_REQUIRED
        or stream.version() != "TLSv1.3"
        or stream.session_reused
        or stream.selected_alpn_protocol() != "http/1.1"
    ):
        raise Denied
    cert = stream.getpeercert()
    der = stream.getpeercert(binary_form=True)
    if (
        not cert
        or not der
        or not ssl.cert_time_to_seconds(cert["notBefore"])
        <= time()
        < ssl.cert_time_to_seconds(cert["notAfter"])
    ):
        raise Denied
    names = cert.get("subjectAltName", ())
    if (
        len(names) != 1
        or names[0][0] != "URI"
        or not re.fullmatch(r"spiffe://[a-z0-9]+(?:[.-][a-z0-9]+)+(?:/[a-z0-9_-]+)+", names[0][1])
    ):
        raise Denied
    workload = Workload(names[0][1], fingerprint(der))
    if workload not in trust.allowed:
        raise Denied
    return workload
