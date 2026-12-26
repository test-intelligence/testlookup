"""Grant status adapter for a trusted private verifier. No token or transport.

The verifier owns provider credentials, checks the original token signature,
audience, marker, type and exact scopes and requires matching live introspection.
Never build these objects from browser fields or unverified token payloads.
"""

import time
from dataclasses import dataclass
from uuid import UUID

from app.core.assistant_exchange import Authority
from app.services.assistant_grants import READ


@dataclass(frozen=True, slots=True, repr=False)
class Status:
    authority: Authority
    issuer: str
    subject: str
    broker: str
    resource: str
    marker: str
    scope: str
    expires: int
    active: bool


def grant_deadline(*, inspect_family, issuer, broker, resource, offline=lambda: True):
    """No caching. A UUID selects one family. No externally supplied route."""

    async def deadline(a):
        if (
            offline() is not False
            or type(a) is not Authority
            or type(a.provider) is not UUID
            or not a.provider.int
            or type(a.grant) is not UUID
            or not a.grant.int
            or any(type(v) is not str or not v for v in (issuer, broker, resource))
            or (a.binding.issuer, a.binding.resource, a.binding.scope) != (issuer, resource, READ)
        ):
            return None
        status = await inspect_family(a.provider)
        valid = (
            offline() is False
            and type(status) is Status
            and type(status.authority) is Authority
            and status.authority == a
            and status.active is True
            and type(status.expires) is int
            and status.expires > time.time()
            and (status.issuer, status.subject, status.broker, status.resource, status.marker, status.scope)
            == (issuer, a.binding.subject, broker, resource, a.provider.hex, READ)
        )

        return status.expires if valid else None

    return deadline


def grant_status(*, inspect_family, issuer, broker, resource, offline=lambda: True):
    deadline = grant_deadline(
        inspect_family=inspect_family, issuer=issuer, broker=broker, resource=resource, offline=offline
    )

    async def active(a):
        return await deadline(a) is not None

    return active
