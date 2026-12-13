"""Bind an on-demand consolidated report to one unambiguous stored mailbox."""
import uuid
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.utils import getaddresses

import idna
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import User, UserRole
from app.services.notification import egress, email_service

_LEGACY_CANDIDATE_LIMIT = 128
_WHITESPACE = " \t\r\n\v\f"
_LEGACY_SYNTAX = r'[[:space:]"(),<>:;\\]'


def _mailbox_parts(address: str) -> tuple[Address, str, str]:
    box = Address(addr_spec=address)
    if not box.username or not box.domain:
        raise ValueError("Incomplete mailbox")
    if box.domain.startswith("[") and box.domain.endswith("]"):
        return box, box.domain.lower(), box.domain.lower()
    ascii_domain = idna.encode(box.domain, uts46=True).decode("ascii").lower()
    return box, ascii_domain, idna.decode(ascii_domain)


async def personal_consolidated_address(db: AsyncSession, user_id: uuid.UUID) -> str | None:
    """Check the original SMTP addr-spec and inspect only bounded legacy aliases.

    The common exact collision uses the lower(email) index. Historical rows may
    predate address validation. An ambiguous or oversized candidate set withholds
    delivery; inactive accounts participate in the uniqueness check.
    """
    address = await db.scalar(select(User.email).where(
        User.id == user_id, User.is_active.is_(True), User.erased_at.is_(None),
        User.principal_type == "human", User.role != UserRole.AGENT.value,
        User.is_service_account.is_(False), User.is_synthetic.is_(False),
    ))
    if not address:
        return None
    try:
        box, ascii_domain, unicode_domain = _mailbox_parts(address)
        if (box.addr_spec != address or box.domain.lower() not in (ascii_domain, unicode_domain)
                or any(ord(c) < 32 or ord(c) == 127 for c in address)):
            return None
        email_service._refuse_erased_recipients(address)
    except (ValueError, HeaderParseError, egress.OfflineEgressBlocked):
        return None

    variants = {address.lower(), box.username.lower() + "@" + ascii_domain, box.username.lower() + "@" + unicode_domain}
    if await db.scalar(select(User.id).where(User.id != user_id, func.lower(User.email).in_(variants)).limit(1)):
        return None
    trimmed = func.btrim(User.email, _WHITESPACE)
    # RFC comments and quoting can interrupt the local part but keep its characters
    # in order before @. Limit parsing to plausible aliases of THIS recipient,
    # treating the LIKE metacharacters of a legitimate local part as literals.
    local_pattern = "%" + "%".join(("!" + c if c in "!%_" else c) for c in box.username.lower()) + "%@%"
    candidates = (await db.scalars(select(User.email).where(User.id != user_id, or_(
        func.lower(trimmed).in_(variants),
        and_(trimmed.op("~")(_LEGACY_SYNTAX), func.lower(trimmed).like(local_pattern, escape="!")),
        # A non-ASCII domain can also be an alternate spelling of an ASCII or IDN domain.
        and_(func.lower(func.split_part(trimmed, "@", 1)) == box.username.lower(),
             func.octet_length(trimmed) != func.char_length(trimmed)),
    )).limit(_LEGACY_CANDIDATE_LIMIT + 1))).all()
    if len(candidates) > _LEGACY_CANDIDATE_LIMIT:
        return None
    for raw in candidates:
        for _, candidate in getaddresses([raw]):
            try:
                other, other_domain, _ = _mailbox_parts(candidate)
            except (ValueError, HeaderParseError):
                continue
            if other.username.lower() == box.username.lower() and other_domain == ascii_domain:
                return None
    return address
