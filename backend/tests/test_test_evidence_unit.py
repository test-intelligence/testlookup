"""TM-5 X4, X7: the parts of files and defects on a result that need no database.

Their behaviour is tested on real PostgreSQL in ``integration/test_test_plan_run_evidence_postgres.py`` and
``integration/test_test_plan_run_defects_postgres.py``.
"""
from __future__ import annotations

import asyncio
import struct
from datetime import datetime, timezone

import pytest

from app.core.config import Settings, settings
from app.services import malware_scan
from app.services import test_evidence_vocab as words
from app.services.defect_jira_service import adf_from_text
from app.worker.test_evidence_runner import _stored_at
from tests.fakes.fake_integrations import adf_problems

# ── names and types ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw, name", [
    ("shot.png", "shot.png"),
    ("D:\\tests\\shot.png", "shot.png"),
    ("../../etc/passwd", "passwd"),
    ("a\r\nSet-Cookie: x.png", "aSet-Cookie: x.png"),
    ("gnp\u202e.exe", "gnp.exe"),
    ("  ", "file"),
    (None, "file"),
    ("x" * 300 + ".png", "x" * 196 + ".png"),
    ("x" * 300, "x" * 200),
])
def test_a_file_keeps_its_own_name_and_nothing_else(raw, name):
    assert words.clean_name(raw) == name


def test_the_download_name_is_safe_in_a_header():
    header = words.attachment_header('Prüfung "1".png')
    assert header == "attachment; filename=\"Pr_fung _1_.png\"; filename*=UTF-8''Pr%C3%BCfung%20%221%22.png"
    header.encode("latin-1")


@pytest.mark.parametrize("extension, content", [
    ("png", b"\x89PNG\r\n\x1a\n.."), ("jpg", b"\xff\xd8\xff\xe0.."), ("gif", b"GIF89a.."),
    ("webp", b"RIFF\x10\0\0\0WEBPVP8 "), ("pdf", b"%PDF-1.7\n"), ("zip", b"PK\x03\x04.."),
    ("mp4", b"\0\0\0\x20ftypisom"), ("webm", b"\x1a\x45\xdf\xa3.."), ("log", b"12:00 started\n"),
    ("txt", "Prüfung".encode("utf-16")), ("json", b"{}"), ("har", b"{}"), ("xml", b"<a/>"), ("csv", b"a,b\n"),
])
def test_a_type_is_known_by_its_first_bytes(extension, content):
    media_type, holds = words.TYPES[extension]
    assert holds(content) and "/" in media_type
    assert not holds(b"MZ\x90\0\x03\0\0\0")


def test_nothing_a_browser_would_run_is_taken():
    assert not {"html", "htm", "svg", "js", "xhtml", "exe", "bat"} & set(words.TYPES)
    assert not {media for media, _check in words.TYPES.values()} & {"text/html", "image/svg+xml", "text/javascript"}


@pytest.mark.parametrize("size, text", [(1, "1 KB"), (2048, "2 KB"), (26_214_400, "25 MB"), (1_572_864, "1.5 MB")])
def test_a_size_reads_as_people_write_it(size, text):
    assert words.size_text(size) == text


# ── the malware scanner ──────────────────────────────────────────────────────


@pytest.fixture
async def scanner(monkeypatch):
    """A daemon that speaks ``INSTREAM`` and gives the answer it is told to; ``None`` hangs up."""
    servers = []

    async def _start(answer):
        got = []

        async def _serve(reader, writer):
            assert await reader.readexactly(10) == b"zINSTREAM\0"
            while size := struct.unpack("!I", await reader.readexactly(4))[0]:
                got.append(await reader.readexactly(size))
            if answer is not None:
                writer.write(answer)
                await writer.drain()
            writer.close()

        server = await asyncio.start_server(_serve, "127.0.0.1", 0)
        servers.append(server)
        monkeypatch.setattr(settings, "MALWARE_SCAN_ADDRESS", f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
        return got

    yield _start
    # An async fixture, so the test's loop is still open here: on Windows a closed one cannot close a server.
    for server in servers:
        server.close()
        await server.wait_closed()


async def test_the_whole_file_is_sent_and_a_clean_answer_is_clean(scanner):
    got = await scanner(b"stream: OK\0")
    content = bytes(range(256)) * 1024
    assert await malware_scan.scan(content) == malware_scan.CLEAN
    assert b"".join(got) == content


async def test_what_the_scanner_found_is_named(scanner):
    await scanner(b"stream: Win.Test.EICAR_HDB-1 FOUND\0")
    with pytest.raises(malware_scan.MalwareFound) as found:
        await malware_scan.scan(b"x")
    assert found.value.signature == "Win.Test.EICAR_HDB-1"


@pytest.mark.parametrize("answer", [None, b"", b"INSTREAM size limit exceeded. ERROR\0", b"stream: \0", b"OK\0"])
async def test_any_other_answer_is_not_a_clean_file(scanner, answer):
    await scanner(answer)
    with pytest.raises(malware_scan.ScannerUnavailable):
        await malware_scan.scan(b"x")


async def test_a_scanner_that_is_slow_or_gone_is_unavailable(monkeypatch):
    async def _silent(_reader, _writer):
        await asyncio.sleep(5)

    server = await asyncio.start_server(_silent, "127.0.0.1", 0)
    monkeypatch.setattr(settings, "MALWARE_SCAN_ADDRESS", f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
    monkeypatch.setattr(settings, "MALWARE_SCAN_TIMEOUT_SECONDS", 0.1)
    with pytest.raises(malware_scan.ScannerUnavailable):
        await malware_scan.scan(b"x")
    server.close()
    with pytest.raises(malware_scan.ScannerUnavailable):
        await malware_scan.scan(b"x")


async def test_without_a_scanner_a_file_says_it_was_not_scanned(monkeypatch):
    monkeypatch.setattr(settings, "MALWARE_SCAN_ADDRESS", "")
    assert malware_scan.address() is None
    assert await malware_scan.scan(b"x") == malware_scan.NOT_SCANNED


@pytest.mark.parametrize("value, address", [
    ("clamav", ("clamav", 3310)), (" clamav:3311 ", ("clamav", 3311)), ("[::1]:3310", ("::1", 3310)),
])
def test_the_scanners_address(monkeypatch, value, address):
    monkeypatch.setattr(settings, "MALWARE_SCAN_ADDRESS", Settings._malware_scan_address(value))
    assert malware_scan.address() == address


@pytest.mark.parametrize("value", ["http://clamav:3310", "clamav:port", "a b", "clamav:3310/x"])
def test_an_address_that_cannot_work_stops_startup(value):
    with pytest.raises(ValueError, match="host:port"):
        Settings._malware_scan_address(value)


# ── the nightly task and the Jira text ───────────────────────────────────────


def test_the_nightly_task_is_on_the_schedule():
    from app.worker.celery_app import celery_app
    from app.worker.tasks import sweep_test_evidence

    assert celery_app.conf.beat_schedule["nightly-test-evidence-sweep"]["task"] == sweep_test_evidence.name


def test_both_storages_say_when_a_file_was_written():
    moment = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert _stored_at(moment) == _stored_at(moment.timestamp()) == moment.timestamp()


def test_the_jira_text_keeps_its_paragraphs_and_lines():
    document = adf_from_text("Steps:\n1. Pay (failed)\n\n\nNotes:\nWhite page\n", [("The defect", "https://t.example/d")])
    assert adf_problems(document) == []
    first, second, link = document["content"]
    assert [part.get("text") for part in first["content"]] == ["Steps:", None, "1. Pay (failed)"]
    assert [part.get("text") for part in second["content"]] == ["Notes:", None, "White page"]
    assert link["content"][0]["marks"] == [{"type": "link", "attrs": {"href": "https://t.example/d"}}]
