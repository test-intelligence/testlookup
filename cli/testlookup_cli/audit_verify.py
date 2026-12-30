"""Check an exported audit trail offline (TM-4 A2, A4): no server, no network.

The JSON file of **Test Management > Audit > Export** holds the entries, a
manifest (how many there are, the SHA-256 of all of them, the project and the
filters, the newest signed checkpoint) and the deployment's signature over the
manifest. This restates the backend's algorithm
(``backend/app/services/test_management_audit_export.py``) without importing
it; ``backend/tests/test_audit_export_cli_parity.py`` pins that both agree.

The public key is the one that verifies a compliance pack.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Any, Mapping, Optional

from cryptography.exceptions import InvalidSignature

from testlookup_cli.pack_verify import SIGNING_ALGORITHM, PublicKeyError, load_public_key

KIND = "testlookup.test_management_audit"
SIGNATURE_LABEL = "testlookup-test-management-audit-v1"
SIGNED_STATEMENT = SIGNATURE_LABEL + "\n{project_id}\n{manifest_sha256}\n{key_id}\n"


class NotAnAuditExport(ValueError):
    """The file is not the JSON export of a test-management audit trail."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def entries_digest(entries: list[Any]) -> str:
    digest = hashlib.sha256()
    for item in entries:
        digest.update(canonical_json_bytes(item))
        digest.update(b"\n")
    return digest.hexdigest()


def _signature_state(doc: Any, manifest: Mapping[str, Any], public_key_pem: Optional[str]) -> str:
    if doc is None:
        return "unsigned"
    digest = hashlib.sha256(canonical_json_bytes(dict(manifest))).hexdigest()
    if (
        not isinstance(doc, dict)
        or doc.get("algorithm") != SIGNING_ALGORITHM
        or doc.get("statement") != SIGNATURE_LABEL
        or doc.get("manifest_sha256") != digest
        or not isinstance(doc.get("key_id"), str)
        or not isinstance(doc.get("signature"), str)
    ):
        return "invalid"
    if public_key_pem is None:
        return "not_checked"
    key_id, public = load_public_key(public_key_pem)
    if key_id != doc["key_id"]:
        return "unknown_key"
    statement = SIGNED_STATEMENT.format(
        project_id=manifest.get("project_id"), manifest_sha256=digest, key_id=key_id,
    )
    try:
        public.verify(base64.b64decode(doc["signature"], validate=True), statement.encode("utf-8"))
    except (InvalidSignature, binascii.Error, ValueError):
        return "invalid"
    return "valid"


def verify_export(data: bytes, *, public_key_pem: Optional[str] = None) -> dict[str, Any]:
    """What the file proves. ``NotAnAuditExport`` when it is another kind of file."""
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise NotAnAuditExport("the file is not JSON; the CSV export has no manifest to check") from exc
    manifest = document.get("manifest") if isinstance(document, dict) else None
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(manifest, dict) or manifest.get("kind") != KIND or not isinstance(entries, list):
        raise NotAnAuditExport("the file is not an exported test-management audit trail")
    return {
        "entries": len(entries),
        "entries_listed": manifest.get("row_count"),
        "entries_match": len(entries) == manifest.get("row_count") and entries_digest(entries) == manifest.get("sha256"),
        "signature": _signature_state(document.get("signature"), manifest, public_key_pem),
        "signing_key_id": (document.get("signature") or {}).get("key_id") if isinstance(document.get("signature"), dict) else None,
        "project_id": manifest.get("project_id"),
        "exported_at": manifest.get("exported_at"),
        "filters": manifest.get("filters"),
        "checkpoint": manifest.get("seal"),
    }


__all__ = ["NotAnAuditExport", "PublicKeyError", "entries_digest", "verify_export"]
