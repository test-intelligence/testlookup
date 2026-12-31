"""``testlookup compliance-pack verify`` — offline pack verification (W11 REL-11).

The packs are built here, in the shape the server writes them (``manifest.json``
listing every file but itself, ``signature.json`` outside it), from a FIXED
Ed25519 seed: no binary pack and no private-key PEM is committed. Exit codes:
0 verified (or unsigned, or not checked without ``--public-key``), 1 tampered
/ invalid / another key / unsigned under ``--require-signature``, 2 unreadable
input or a usage error. No request is ever made.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import tracemalloc
import uuid
import zipfile
import zlib
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typer.testing import CliRunner

from testlookup_cli import client, pack_verify
from testlookup_cli.app import app

PACK_ID = uuid.UUID("2b0f4c9e-55aa-4d7e-9c1b-0d3e6f7a8b9c")
FILES = {
    "README.md": b"# TestLookup Compliance Pack\n",
    "decision.json": b'{\n  "recommendation": "GO"\n}',
    "release.json": b'{\n  "name": "2026.10"\n}',
}


def _private(seed: int = 5) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes([seed]) * 32)


def _public_pem(seed: int = 5) -> str:
    return _private(seed).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()


def _key_id(seed: int = 5) -> str:
    raw = _private(seed).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return "k-" + hashlib.sha256(raw).hexdigest()[:16]


def _manifest(files: dict[str, bytes]) -> bytes:
    return json.dumps({
        "format_version": 1,
        "files": [
            {"name": n, "bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()} for n, d in sorted(files.items())
        ],
    }, indent=2, sort_keys=True).encode()


def _pack(*, signed: bool = True, files: dict[str, bytes] | None = None, seed: int = 5,
          tamper: dict[str, bytes] | None = None, extra: dict[str, bytes] | None = None) -> tuple[bytes, str]:
    files = dict(files or FILES)
    manifest = _manifest(files)
    digest = hashlib.sha256(manifest).hexdigest()
    members = [("manifest.json", manifest)] + sorted({**files, **(tamper or {})}.items()) + sorted((extra or {}).items())
    if signed:
        statement = f"testlookup-compliance-pack-v1\n{PACK_ID}\n{digest}\n{_key_id(seed)}\n".encode()
        doc = {
            "format_version": 1, "algorithm": "ed25519", "statement": "testlookup-compliance-pack-v1",
            "pack_id": str(PACK_ID), "manifest_sha256": digest, "key_id": _key_id(seed),
            "signed_at": "2026-10-23T10:00:00+00:00",
            "signature": base64.b64encode(_private(seed).sign(statement)).decode(),
        }
        members.append(("signature.json", json.dumps(doc, indent=2, sort_keys=True).encode()))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buffer.getvalue(), digest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    async def _refuse(*_args, **_kwargs):  # pragma: no cover - asserted never called
        raise AssertionError("compliance-pack verify must not make a request")

    monkeypatch.setattr(client, "request", _refuse)


def _write(tmp_path: Path, name: str, data: bytes | str) -> Path:
    path = tmp_path / name
    if isinstance(data, str):
        path.write_text(data, encoding="ascii")
    else:
        path.write_bytes(data)
    return path


def _run(*argv: str):
    return CliRunner().invoke(app, ["compliance-pack", "verify", *argv])


def test_a_signed_pack_with_its_public_key_verifies(tmp_path):
    blob, digest = _pack()
    result = _run(str(_write(tmp_path, "pack.zip", blob)), "--public-key", str(_write(tmp_path, "k.pem", _public_pem())),
                  "--manifest-sha256", digest)
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"OK: signature valid (key {_key_id()}), 3/3 files match"


def test_an_edited_file_is_named_and_exits_1(tmp_path):
    blob, _ = _pack(tamper={"decision.json": b'{\n  "recommendation": "NO_GO"\n}'})
    result = _run(str(_write(tmp_path, "pack.zip", blob)), "--public-key", str(_write(tmp_path, "k.pem", _public_pem())))
    assert result.exit_code == 1, result.output
    assert "TAMPERED: decision.json does not match the manifest" in result.output
    assert "OK:" not in result.output


def test_an_unlisted_file_and_a_missing_file_are_named(tmp_path):
    files = dict(FILES)
    blob, _ = _pack(files=files, extra={"notes.txt": b"added"})
    extra = _run(str(_write(tmp_path, "a.zip", blob)))
    assert extra.exit_code == 1 and "TAMPERED: notes.txt is not listed in the manifest" in extra.output

    manifest = _manifest(files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("manifest.json", manifest)
        zf.writestr("README.md", FILES["README.md"])
    missing = _run(str(_write(tmp_path, "b.zip", buffer.getvalue())))
    assert missing.exit_code == 1
    assert "TAMPERED: decision.json is missing from the pack" in missing.output
    assert "TAMPERED: release.json is missing from the pack" in missing.output


def test_a_wrong_public_key_names_both_keys_and_exits_1(tmp_path):
    blob, _ = _pack()
    result = _run(str(_write(tmp_path, "pack.zip", blob)), "--public-key", str(_write(tmp_path, "k.pem", _public_pem(9))))
    assert result.exit_code == 1, result.output
    assert result.output.strip() == (
        f"TAMPERED: the pack is signed by key {_key_id()}, but --public-key is {_key_id(9)}"
    )


def test_without_a_public_key_the_signature_is_not_checked(tmp_path):
    blob, _ = _pack()
    result = _run(str(_write(tmp_path, "pack.zip", blob)))
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "OK: 3/3 files match; signature not checked (no --public-key)"


def test_an_unsigned_pack_fails_against_a_key_unless_allowed(tmp_path):
    blob, _ = _pack(signed=False)
    pack = str(_write(tmp_path, "pack.zip", blob))
    pem = str(_write(tmp_path, "k.pem", _public_pem()))
    # With a key given, an unsigned pack fails: a signed pack with signature.json
    # removed and the manifest rebuilt looks exactly like this one.
    plain = _run(pack, "--public-key", pem)
    assert plain.exit_code == 1
    assert "carries no signature" in plain.output and "--allow-unsigned" in plain.output
    assert "OK:" not in plain.output
    allowed = _run(pack, "--public-key", pem, "--allow-unsigned")
    assert allowed.exit_code == 0
    assert allowed.output.strip() == "OK: 3/3 files match; the pack is unsigned (tamper-evident only)"
    no_key = _run(pack)
    assert no_key.exit_code == 0, "without a key nothing was claimed about a signature"
    required = _run(pack, "--public-key", pem, "--require-signature")
    assert required.exit_code == 1
    assert "unsigned (--require-signature)" in required.output
    usage = _run(pack, "--require-signature")
    assert usage.exit_code == 2, "--require-signature needs a key to check"


def test_a_manifest_that_does_not_match_the_recorded_digest(tmp_path):
    blob, digest = _pack()
    pack = str(_write(tmp_path, "pack.zip", blob))
    result = _run(pack, "--manifest-sha256", "0" * 64)
    assert result.exit_code == 1
    assert "TAMPERED: the manifest does not match --manifest-sha256" in result.output
    assert _run(pack, "--manifest-sha256", digest.upper()).exit_code == 0


def test_a_replaced_signature_is_invalid(tmp_path):
    blob, _ = _pack()
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        members = [(i.filename, zf.read(i)) for i in zf.infolist()]
    doc = json.loads(dict(members)["signature.json"])
    doc["signature"] = base64.b64encode(_private().sign(b"another statement")).decode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members:
            zf.writestr(name, json.dumps(doc).encode() if name == "signature.json" else data)
    result = _run(str(_write(tmp_path, "pack.zip", buffer.getvalue())), "--public-key",
                  str(_write(tmp_path, "k.pem", _public_pem())))
    assert result.exit_code == 1
    assert result.output.strip() == "TAMPERED: the signature does not match this pack"


def test_json_prints_the_verification(tmp_path):
    blob, _ = _pack()
    result = _run(str(_write(tmp_path, "pack.zip", blob)), "--public-key", str(_write(tmp_path, "k.pem", _public_pem())),
                  "--json")
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert (body["result"], body["signature"], body["chain"]) == ("verified", "valid", "intact")
    assert body["pack_id"] == str(PACK_ID) and body["signing_key_id"] == _key_id()
    assert [f["status"] for f in body["files"]] == ["ok", "ok", "ok"]


@pytest.mark.parametrize("payload", [b"not a zip at all", b"PK\x03\x04truncated"])
def test_a_non_zip_exits_2(tmp_path, payload):
    result = _run(str(_write(tmp_path, "pack.zip", payload)))
    assert result.exit_code == 2
    assert "not a ZIP file" in result.output
    as_json = _run(str(_write(tmp_path, "pack2.zip", payload)), "--json")
    assert as_json.exit_code == 2 and json.loads(as_json.output)["result"] == "unreadable"


def test_unreadable_inputs_exit_2(tmp_path):
    blob, _ = _pack()
    pack = str(_write(tmp_path, "pack.zip", blob))
    assert _run(str(tmp_path / "absent.zip")).exit_code == 2
    not_pem = _run(pack, "--public-key", str(_write(tmp_path, "k.pem", "not a key")))
    assert not_pem.exit_code == 2 and "not a PEM public key" in not_pem.output
    rsa_like = _run(pack, "--public-key", str(tmp_path / "absent.pem"))
    assert rsa_like.exit_code == 2


# ── a pack whose members state one size and hold another ─────────────────────
#
# ``zipfile`` cuts a member to the size the pack states only AFTER it has unpacked all the member holds,
# and it cannot read a bzip2 or LZMA member in bounded pieces at all. The verifier answers for such a
# pack either way; what the tests below measure is how much it unpacked first (memory, never time).

MB = 1024 * 1024
HELD = 32 * MB            # what the crafted member holds: zeros, a few kilobytes once packed
STATED = 100              # the size the pack states for it
BOUND = 8 * MB            # the most the verifier may hold at once; it held 2.3 times HELD before
ZEROS = b"\0" * HELD
OTHER_METHODS = [
    method for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, getattr(zipfile, "ZIP_ZSTANDARD", None))
    if method is not None
]
HOLDS_MORE = {
    "the checksum of what is held": None,
    "the checksum of what is stated": ZEROS[:STATED],
    "the checksum of one byte more": ZEROS[:STATED + 1],
}


def _crafted(blob: bytes, name: str, payload: bytes, *, method: int = zipfile.ZIP_DEFLATED,
             stated: int | None = None, checksum_of: bytes | None = None) -> bytes:
    """The pack with ``name`` holding ``payload``. ``stated`` (and the CRC-32 of ``checksum_of``) are
    then written over what the member's local header and its directory record say."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(buffer, "w") as target:
        for info in source.infolist():
            if info.filename != name:
                target.writestr(info.filename, source.read(info), compress_type=zipfile.ZIP_DEFLATED)
        target.writestr(zipfile.ZipInfo(name), payload, compress_type=method)
    out = bytearray(buffer.getvalue())
    if stated is None:
        return bytes(out)
    with zipfile.ZipFile(io.BytesIO(bytes(out))) as archive:
        local, record = archive.getinfo(name).header_offset, archive.start_dir
    while out[record + 46:record + 46 + struct.unpack_from("<H", out, record + 28)[0]] != name.encode():
        record += 46 + sum(struct.unpack_from("<HHH", out, record + 28))
    assert out[local:local + 4] == b"PK\x03\x04" and out[record:record + 4] == b"PK\x01\x02"
    for start, checksum_at, size_at in ((local, 14, 22), (record, 16, 24)):
        if checksum_of is not None:
            struct.pack_into("<L", out, start + checksum_at, zlib.crc32(checksum_of))
        struct.pack_into("<L", out, start + size_at, stated)
    with zipfile.ZipFile(io.BytesIO(bytes(out))) as archive:
        assert archive.getinfo(name).file_size == stated
    return bytes(out)


def _verified(blob: bytes) -> dict:
    """The verification of ``blob``, and never more than ``BOUND`` held to reach it."""
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before = tracemalloc.get_traced_memory()[0]
        answer = pack_verify.verify_pack_bytes(blob, recorded_manifest_sha256=None, public_keys={})
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        tracemalloc.stop()
    assert peak < BOUND, f"{peak / MB:.1f} MB were held to verify a pack of {len(blob)} bytes"
    return answer


def test_plain_zipfile_unpacks_all_that_a_crafted_member_holds():
    """The premise, on this Python: what the verifier must not do."""
    blob = _crafted(_pack(signed=False)[0], "manifest.json", ZEROS, stated=STATED)
    assert len(blob) < 100_000
    tracemalloc.start()
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive, pytest.raises(zipfile.BadZipFile):
            archive.read("manifest.json")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak >= HELD


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_manifest_that_holds_more_than_it_states_is_not_unpacked(tmp_path, how):
    blob = _crafted(_pack(signed=False)[0], "manifest.json", ZEROS, stated=STATED, checksum_of=HOLDS_MORE[how])
    answer = _verified(blob)
    assert (answer["result"], answer["chain"], answer["reason"]) == (
        "tampered", "broken", pack_verify.REASON_MANIFEST_UNREADABLE,
    )
    shown = _run(str(_write(tmp_path, "pack.zip", blob)))
    assert shown.exit_code == 1 and "TAMPERED: manifest.json cannot be read" in shown.output
    assert "OK:" not in shown.output


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_listed_file_that_holds_more_than_it_states_is_a_changed_file(tmp_path, how):
    """The manifest lists the digest of the 100 bytes the pack states; the member holds 32 MB."""
    honest = _pack(signed=False, files={**FILES, "decision.json": ZEROS[:STATED]})[0]
    assert _verified(honest)["result"] == "verified"
    blob = _crafted(honest, "decision.json", ZEROS, stated=STATED, checksum_of=HOLDS_MORE[how])
    answer = _verified(blob)
    assert answer["result"] == "tampered"
    assert [(f["name"], f["status"], f["actual_sha256"]) for f in answer["files"] if f["status"] != "ok"] == [
        ("decision.json", "mismatch", None),
    ]
    shown = _run(str(_write(tmp_path, "pack.zip", blob)))
    assert shown.exit_code == 1 and "TAMPERED: decision.json does not match the manifest" in shown.output


@pytest.mark.parametrize("method", OTHER_METHODS)
def test_a_member_packed_with_another_method_is_not_read(method):
    """One bounded ``read`` of a bzip2 or LZMA member unpacks all of it, so such a member is not opened."""
    assert {zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA} <= set(OTHER_METHODS)
    manifest = _crafted(_pack(signed=False)[0], "manifest.json", ZEROS, method=method, stated=STATED)
    assert _verified(manifest)["reason"] == pack_verify.REASON_MANIFEST_UNREADABLE
    honest = _pack(signed=False, files={**FILES, "decision.json": ZEROS})[0]
    listed = _verified(_crafted(honest, "decision.json", ZEROS, method=method))
    assert listed["result"] == "tampered"
    assert [(f["name"], f["status"]) for f in listed["files"] if f["status"] != "ok"] == [("decision.json", "mismatch")]
    unlisted = _verified(_crafted(_pack(signed=False)[0], "notes.bin", ZEROS, method=method))
    assert [(f["name"], f["status"], f["actual_sha256"]) for f in unlisted["files"] if f["status"] != "ok"] == [
        ("notes.bin", "unexpected", None),
    ]


def test_a_stored_pack_and_a_large_honest_file_still_verify():
    blob, _ = _pack(signed=False, files={**FILES, "evidence.bin": ZEROS})
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as target:
        for info in source.infolist():
            target.writestr(info.filename, source.read(info))
    for pack in (blob, buffer.getvalue()):
        answer = _verified(pack)
        assert (answer["result"], answer["chain"], answer["files_ok"]) == ("verified", "intact", 4)


def test_the_key_id_matches_the_servers_rule():
    key_id, _ = pack_verify.load_public_key(_public_pem())
    assert key_id == _key_id()
    assert pack_verify.SIGNED_STATEMENT.format(pack_id="p", manifest_sha256="m", key_id="k") == (
        "testlookup-compliance-pack-v1\np\nm\nk\n"
    )


def test_the_group_is_registered():
    result = CliRunner().invoke(app, ["compliance-pack", "--help"])
    assert result.exit_code == 0
    assert "verify" in result.output
