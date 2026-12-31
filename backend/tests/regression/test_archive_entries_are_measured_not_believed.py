"""No reader of an uploaded archive goes by the sizes the archive states for its entries.

``zipfile`` cuts an entry to its stated size only after it has unpacked all
that the entry holds. The Word documents of the knowledge base and of a
release's phases (python-docx reads parts whole) and the pack verifier (it read
the manifest whole after a look at its stated size) relied on the stated size.
The report and project archives were read in pieces of 1 MB, and accepted a
deflated entry cut to its stated size when its checksum was written for the cut.

Whether a piece of a bzip2, LZMA or Zstandard entry is bounded depends on the
Python: one ``read(n)`` unpacks whatever it read on 3.14.7 and older (3.11.15,
3.12.13 and 3.13.14 too), and stops at ``n`` from 3.14.8 (3.11.18, 3.12.16 and
3.13.18 too). The readers do not go by that: such an entry is refused before a
decoder is made for it, and that is what is asserted here, on any Python.

``safe_archive.member_chunks`` is the one way an entry is read now. Each
refusal is asserted with the most memory the call held (``tests/crafted_archives.py``);
the workbook of a test case import has its own module beside this one.
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import warnings
import zipfile
from contextlib import closing, contextmanager

import pytest

from app.core.release_planning import PRD_BAD_DOCX
from app.services import compliance_pack_verify as verifier
from app.services import project_import_service as project_import
from app.services import release_phase_generator as phases
from app.services import safe_archive
from app.services.connectors import document_connector as documents
from app.services.connectors.base import ConnectorFetchError
from app.services.safe_archive import UnsafeZipError, measure_zip, member_bytes, member_chunks, safe_extract_zip, scan_zip
from tests.crafted_archives import (
    BOUND,
    HELD,
    LISTINGS,
    MB,
    STATED,
    UNBOUNDED_METHODS,
    archive_of,
    damaged,
    listing,
    packing_methods,
    peak_of,
    restated,
    with_end_records_changed,
    with_entry,
)

ZEROS = b"\0" * HELD
CAPS = {"max_total": 200 * MB, "max_entries": 5000, "max_entry": 50 * MB, "max_ratio": 100_000}
PLAIN = archive_of({"a-result.json": b'{"name": "a"}', "b-result.json": b'{"name": "b"}'})
HOLDS_MORE = {
    "the checksum of what is held": None,
    "the checksum of what is stated": ZEROS[:STATED],
    "the checksum of one byte more": ZEROS[:STATED + 1],
}


def _holding_more(raw: bytes, name: str, how: str) -> bytes:
    return with_entry(raw, name, ZEROS, stated=STATED, checksum_of=HOLDS_MORE[how])


def _refused(call, code: str, exception=UnsafeZipError):
    peak, refusal = peak_of(call)
    assert isinstance(refusal, exception), refusal
    assert getattr(refusal, "code", code) == code, refusal
    assert peak < BOUND, f"{peak / MB:.1f} MB were held to refuse the archive"
    return refusal


def _entry(raw: bytes, name: str):
    archive = zipfile.ZipFile(io.BytesIO(raw))
    return archive, archive.getinfo(name)


# ── the one reader: safe_archive.member_chunks ───────────────────────────────


def test_the_methods_that_are_read_are_the_two_that_stop_at_a_bound():
    assert safe_archive.BOUNDED_METHODS == {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
    assert set(packing_methods().values()) == safe_archive.BOUNDED_METHODS | set(UNBOUNDED_METHODS.values())
    assert {"bzip2", "lzma"} <= set(UNBOUNDED_METHODS)


@pytest.fixture
def decoders_made(monkeypatch):
    """The packing methods that ``zipfile`` made a decoder for, in order."""
    made: list[int] = []
    make = zipfile._get_decompressor

    def recording(compress_type):
        made.append(compress_type)
        return make(compress_type)

    monkeypatch.setattr(zipfile, "_get_decompressor", recording)
    return made


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_an_entry_of_another_method_never_reaches_its_decoder(method, decoders_made):
    """What such a decoder does with a bounded read depends on the Python, so no reader gets that far.

    Measured: 4 KB asked of an entry of 32 MB unpack all of it on Python 3.14.7, and 4 KB on 3.14.8.
    """
    packed = UNBOUNDED_METHODS[method]
    alone = archive_of({"a": ZEROS}, packed)
    beside = with_entry(PLAIN, "b-result.json", ZEROS, packed)
    manifest = with_entry(PLAIN, "manifest.json", ZEROS, packed, stated=STATED)

    archive, entry = _entry(alone, "a")
    decoders_made.clear()                                           # building the archives above read PLAIN
    with archive.open(entry):                                       # the control: opening it does make the decoder
        pass
    assert decoders_made == [packed]

    decoders_made.clear()
    _refused(lambda: list(member_chunks(archive, entry)), "unsupported_compression")
    _refused(lambda: member_bytes(archive, entry, HELD), "unsupported_compression")
    _refused(lambda: measure_zip(io.BytesIO(beside), max_total=200 * MB, max_entries=5000), "unsupported_compression")
    _refused(lambda: safe_extract_zip(beside), "unsupported_compression")
    _refused(lambda: scan_zip(io.BytesIO(beside), **CAPS), "unsupported_compression")
    _refused(_preflight(manifest), "unsafe_archive", project_import.ProjectImportFailed)
    pack = with_entry(_pack(), "manifest.json", ZEROS, packed, stated=STATED)
    assert verifier.verify_pack_bytes(pack, recorded_manifest_sha256=None, public_keys={})["result"] == "tampered"
    assert packed not in decoders_made, decoders_made
    assert zipfile.ZIP_DEFLATED in decoders_made                    # the readers did open the entries they do read


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_an_entry_of_another_method_is_not_read(method):
    archive, entry = _entry(archive_of({"a": ZEROS}, UNBOUNDED_METHODS[method]), "a")
    refusal = _refused(lambda: list(member_chunks(archive, entry)), "unsupported_compression")
    assert "only Deflate is" in refusal.message and "ordinary ZIP" in refusal.message


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_an_entry_comes_whole_in_pieces_of_at_most_a_megabyte(method):
    data = bytes(range(256)) * (3 * MB // 256) + b"tail"
    archive, entry = _entry(archive_of({"a": data}, method), "a")
    peak, pieces = peak_of(lambda: [len(piece) for piece in member_chunks(archive, entry)])
    assert sum(pieces) == len(data) and max(pieces) == MB and peak < BOUND
    assert b"".join(member_chunks(archive, entry)) == data
    assert member_bytes(archive, entry, len(data)) == data


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_an_entry_that_holds_more_than_it_states_is_refused(how):
    archive, entry = _entry(_holding_more(PLAIN, "b-result.json", how), "b-result.json")
    assert entry.file_size == STATED
    refusal = _refused(lambda: list(member_chunks(archive, entry, unreadable="Entry 2 could not be read.")), "bad_zip")
    assert refusal.message == "Entry 2 could not be read."
    _refused(lambda: member_bytes(archive, entry, STATED), "bad_zip")


def test_a_stored_entry_that_holds_more_than_it_states_is_refused():
    raw = restated(archive_of({"a": b"x" * 1000}, zipfile.ZIP_STORED), "a", STATED, checksum_of=b"x" * (STATED + 1))
    archive, entry = _entry(raw, "a")
    _refused(lambda: list(member_chunks(archive, entry)), "bad_zip")


def test_an_entry_that_holds_less_than_it_states_is_read_as_what_it_holds():
    archive, entry = _entry(restated(PLAIN, "a-result.json", 5000), "a-result.json")
    assert b"".join(member_chunks(archive, entry)) == b'{"name": "a"}'


def test_a_damaged_and_an_encrypted_entry_are_refused():
    damaged = bytearray(archive_of({"a": b"some text that is stored as it is"}, zipfile.ZIP_STORED))
    damaged[damaged.index(b"some text")] ^= 0xFF
    archive, entry = _entry(bytes(damaged), "a")
    _refused(lambda: list(member_chunks(archive, entry)), "bad_zip")
    entry.flag_bits |= 0x1
    _refused(lambda: list(member_chunks(archive, entry)), "bad_zip")


def test_member_bytes_reads_nothing_of_an_entry_that_states_more_than_the_limit():
    archive, entry = _entry(archive_of({"a": ZEROS}), "a")
    _refused(lambda: member_bytes(archive, entry, HELD - 1), "zip_bomb")
    assert len(member_bytes(archive, entry, HELD)) == HELD


def test_leaving_the_pieces_early_closes_the_entry():
    archive, entry = _entry(archive_of({"a": ZEROS}), "a")
    with closing(member_chunks(archive, entry)) as pieces:
        assert len(next(pieces)) == MB
    archive.close()
    assert archive.fp is None


# ── safe_archive.measure_zip: for a file another library opens by itself ─────


def test_measuring_counts_what_the_archive_holds():
    assert measure_zip(io.BytesIO(PLAIN), max_total=26, max_entries=2) == 26
    assert measure_zip(io.BytesIO(restated(PLAIN, "a-result.json", 5000)), max_total=5013, max_entries=2) == 26


def test_measuring_refuses_what_is_stated_past_the_limit_without_unpacking_it():
    _refused(lambda: measure_zip(io.BytesIO(PLAIN), max_total=25, max_entries=2), "zip_too_large")
    _refused(lambda: measure_zip(io.BytesIO(archive_of({"a": ZEROS})), max_total=HELD - 1, max_entries=1), "zip_too_large")
    # stating more than is held is taken at its word: the stated total is what a reader may be made to hold
    _refused(lambda: measure_zip(io.BytesIO(restated(PLAIN, "a-result.json", 5000)), max_total=5012, max_entries=2),
             "zip_too_large")


def test_measuring_refuses_more_entries_than_allowed_before_and_after_they_are_listed():
    listed = listing(100_000)                                         # 4.5 MB that list one empty entry over and over
    _refused(lambda: measure_zip(io.BytesIO(listed), max_total=MB, max_entries=5000), "too_many_entries")
    _refused(lambda: measure_zip(io.BytesIO(PLAIN), max_total=MB, max_entries=1), "too_many_entries")


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_measuring_refuses_an_entry_that_holds_more_than_it_states(how):
    crafted = _holding_more(PLAIN, "b-result.json", how)
    _refused(lambda: measure_zip(io.BytesIO(crafted), max_total=200 * MB, max_entries=5000), "bad_zip")


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_measuring_refuses_an_entry_of_another_method(method):
    crafted = with_entry(PLAIN, "b-result.json", ZEROS, UNBOUNDED_METHODS[method])
    _refused(lambda: measure_zip(io.BytesIO(crafted), max_total=200 * MB, max_entries=5000), "unsupported_compression")


def test_an_entry_whose_header_lies_outside_the_file_is_a_bad_zip():
    """It raised a bare ``ValueError`` (a negative seek), which a caller reports as its own fault."""
    raw = LISTINGS["a signature inside the end record"](3)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert len(archive.infolist()) == 3 and archive.infolist()[0].header_offset < 0
    _refused(lambda: measure_zip(io.BytesIO(raw), max_total=MB, max_entries=10), "bad_zip")
    _refused(lambda: safe_extract_zip(raw), "bad_zip")
    _refused(lambda: scan_zip(io.BytesIO(raw), **CAPS), "bad_zip")


def test_measuring_refuses_what_is_no_archive():
    for raw in (b"", b"PK\x03\x04 cut off", b"not an archive at all"):
        _refused(lambda: measure_zip(io.BytesIO(raw), max_total=MB, max_entries=10), "bad_zip")


def test_after_measuring_the_plain_read_of_every_entry_stays_within_the_limit():
    """What the measuring is for: the library that opens the same bytes next reads entries whole."""
    limit = 4 * MB
    honest = archive_of({"a": b"\1" * MB, "b": b"\2" * (2 * MB)})
    assert measure_zip(io.BytesIO(honest), max_total=limit, max_entries=10) == 3 * MB
    with zipfile.ZipFile(io.BytesIO(honest)) as archive:
        peak, sizes = peak_of(lambda: [len(archive.read(name)) for name in archive.namelist()])
    assert sizes == [MB, 2 * MB] and peak < 2 * limit


# ── a long directory, wherever ``zipfile`` will find it ──────────────────────
#
# ``zipfile.ZipFile()`` builds an object for every entry a directory lists, before anyone can count them.
# ``safe_archive`` therefore walks the directory itself first. That only helps where it finds the
# directory ``zipfile`` is going to read: it missed a ZIP64 end record more than 64 KB from the end, and
# an end record with a second signature inside it, and such an archive cost what the count was there to save.

LISTED = 100_000


@contextmanager
def _quiet():
    """``zipfile`` warns that the entries of such a directory overlap. They do: it is one entry, listed often."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        yield


@pytest.mark.parametrize("shape", sorted(LISTINGS))
def test_zipfile_lists_every_shape_of_long_directory_and_pays_for_each_entry(shape):
    """The premise: each shape is one ``zipfile`` reads, at some 40 MB for 100,000 entries."""
    raw = LISTINGS[shape](LISTED)
    assert len(raw) < 5 * MB
    peak, archive = peak_of(lambda: zipfile.ZipFile(io.BytesIO(raw)))
    assert isinstance(archive, zipfile.ZipFile), archive
    assert len(archive.infolist()) == LISTED and peak > 3 * BOUND


@pytest.mark.parametrize("shape", sorted(LISTINGS))
def test_a_long_directory_is_refused_before_zipfile_lists_it(shape):
    raw = LISTINGS[shape](LISTED)
    for call in (
        lambda: measure_zip(io.BytesIO(raw), max_total=MB, max_entries=5000),
        lambda: safe_extract_zip(raw),
        lambda: scan_zip(io.BytesIO(raw), **CAPS),
    ):
        refusal = _refused(call, "too_many_entries")
        assert refusal.message == "Archive has more than 5000 entries; the limit is 5000."   # the walk's sentence


@pytest.mark.parametrize("shape", sorted(set(LISTINGS) - {"a signature inside the end record"}))
def test_a_short_directory_of_the_same_shape_is_read(shape):
    raw = LISTINGS[shape](3)
    with _quiet():
        assert measure_zip(io.BytesIO(raw), max_total=MB, max_entries=3) == 0
        assert safe_extract_zip(raw) == {"a": b""}
        assert [member.name for member in scan_zip(io.BytesIO(raw), **CAPS)] == ["a", "a", "a"]
    _refused(lambda: measure_zip(io.BytesIO(raw), max_total=MB, max_entries=2), "too_many_entries")


def test_the_entries_are_counted_again_once_they_are_listed(monkeypatch):
    """Should the walk ever miss a directory that ``zipfile`` reads, the list is still refused."""
    monkeypatch.setattr(safe_archive, "_refuse_oversized_directory", lambda *_args: None)
    for call in (
        lambda: measure_zip(io.BytesIO(PLAIN), max_total=MB, max_entries=1),
        lambda: safe_extract_zip(PLAIN, max_entries=1),
        lambda: scan_zip(io.BytesIO(PLAIN), **{**CAPS, "max_entries": 1}),
    ):
        assert _refused(call, "too_many_entries").message == "Archive has 2 entries; the limit is 1."


#: Fixed, so that a failure names an archive that can be built again. The same checks were run over
#: 300,000 (the directory) and 60,000 (damage) archives on Python 3.11 and 3.14 while this was written.
SEED = 20261230


def test_whatever_zipfile_lists_was_counted_first():
    """The property the shapes above are six cases of, over 6,000 archives whose end records were changed.

    On main 9 in 100 of such archives got past the count and were then listed by ``zipfile``."""
    rng = random.Random(SEED)
    bases = [build(300) for _, build in sorted(LISTINGS.items())]
    listed_by_zipfile = 0
    for round_ in range(6000):
        raw = with_end_records_changed(rng, rng.choice(bases))
        try:
            safe_archive._refuse_oversized_directory(io.BytesIO(raw), 100)
        except UnsafeZipError as refusal:
            assert refusal.code == "too_many_entries"
            continue
        try:
            with _quiet(), zipfile.ZipFile(io.BytesIO(raw)) as archive:
                listed = len(archive.infolist())
        except Exception:  # noqa: BLE001 -- what zipfile cannot open, it does not list
            continue
        listed_by_zipfile += 1
        assert listed <= 100, f"round {round_}: {listed} entries were listed that had not been counted"
    assert listed_by_zipfile > 20                                     # the comparison did take place


def test_a_damaged_archive_is_refused_and_nothing_else_is_raised():
    """4,000 archives with bytes changed at random. On main 262 of them raised a bare ``ValueError``
    ("negative seek value") from the report and project readers and 19 a ``NotImplementedError``,
    which a caller takes for a fault of its own, not of the file."""
    rng = random.Random(SEED)
    comment = io.BytesIO()
    with zipfile.ZipFile(comment, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.comment = b"a comment " * 20
        archive.writestr("a-result.json", b'{"tests": []}' * 40)
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as archive:
        with archive.open(zipfile.ZipInfo("a-result.json"), "w", force_zip64=True) as member:
            member.write(b'{"tests": []}' * 40)
    bases = [PLAIN, archive_of({"a.json": b"{}" * 300, "b/notes.txt": b"plain text " * 30}, zipfile.ZIP_STORED),
             comment.getvalue(), big.getvalue()]
    outcomes: dict[str, int] = {}
    for round_ in range(4000):
        raw = damaged(rng, rng.choice(bases))
        for call in (
            lambda: measure_zip(io.BytesIO(raw), max_total=MB, max_entries=50),
            lambda: safe_extract_zip(raw),
            lambda: list(scan_zip(io.BytesIO(raw), **CAPS)),
        ):
            try:
                with _quiet():
                    call()
                outcome = "read"
            except UnsafeZipError as refusal:
                outcome = refusal.code
            except Exception as other:  # noqa: BLE001
                raise AssertionError(f"round {round_}: {type(other).__name__}: {other}") from other
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
    assert outcomes["bad_zip"] > 1000 and outcomes["read"] > 1000, outcomes     # both happened, often


# ── report archives (safe_extract_zip) and project archives (scan_zip) ───────


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
@pytest.mark.parametrize("stated", [None, STATED])
def test_a_report_archive_with_an_entry_of_another_method_is_refused_unread(method, stated):
    """Before, on Python 3.14.7 and older: ``read(1 MB)`` of the entry unpacked all 32 MB, and the size limits
    were compared afterwards."""
    crafted = with_entry(PLAIN, "b-result.json", ZEROS, UNBOUNDED_METHODS[method], stated=stated)
    assert len(crafted) < 20_000
    _refused(lambda: safe_extract_zip(crafted), "unsupported_compression")
    refusal = _refused(lambda: scan_zip(io.BytesIO(crafted), **CAPS), "unsupported_compression")
    assert "b-result.json" not in refusal.message                   # a scan's sentences carry no entry name


def test_an_entry_that_is_skipped_by_name_is_not_read_whatever_its_method():
    crafted = with_entry(PLAIN, "__MACOSX/._b", ZEROS, UNBOUNDED_METHODS["bzip2"])
    peak, files = peak_of(lambda: safe_extract_zip(crafted, skip_name=lambda name: "__MACOSX" in name))
    assert sorted(files) == ["a-result.json", "b-result.json"] and peak < BOUND


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_report_or_project_archive_whose_entry_holds_more_than_it_states_is_refused(how):
    """A scanned project archive is opened again afterwards, and a pack verifier and a storage provider
    read entries whole: what passes the scan must hold what it states."""
    crafted = _holding_more(PLAIN, "b-result.json", how)
    assert _refused(lambda: safe_extract_zip(crafted), "bad_zip").message == "An entry of the archive could not be read."
    assert _refused(lambda: scan_zip(io.BytesIO(crafted), **CAPS), "bad_zip").message == "Entry 2 could not be read."


def test_an_ordinary_archive_is_extracted_and_scanned_as_before():
    assert safe_extract_zip(PLAIN) == {"a-result.json": b'{"name": "a"}', "b-result.json": b'{"name": "b"}'}
    scanned = scan_zip(io.BytesIO(PLAIN), **CAPS)
    assert [(member.name, member.size) for member in scanned] == [("a-result.json", 13), ("b-result.json", 13)]
    assert scanned[0].sha256 == hashlib.sha256(b'{"name": "a"}').hexdigest()


# ── the project import reads its manifest BEFORE that scan ───────────────────


def _preflight(raw: bytes):
    return lambda: project_import._preflight_sync(io.BytesIO(raw), {})


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_a_project_archive_whose_manifest_is_packed_with_another_method_is_refused_unread(method):
    small = archive_of({"manifest.json": b"{}"}, UNBOUNDED_METHODS[method])
    refusal = _refused(_preflight(small), "unsafe_archive", project_import.ProjectImportFailed)
    assert "only Deflate is" in refusal.message
    crafted = with_entry(PLAIN, "manifest.json", ZEROS, UNBOUNDED_METHODS[method], stated=STATED)
    _refused(_preflight(crafted), "unsafe_archive", project_import.ProjectImportFailed)


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_project_archive_whose_manifest_holds_more_than_it_states_is_refused(how):
    crafted = _holding_more(PLAIN, "manifest.json", how)
    _refused(_preflight(crafted), "not_a_zip", project_import.ProjectImportFailed)


def test_a_manifest_past_its_limit_is_still_no_project_export():
    assert project_import._MANIFEST_MAX_BYTES < HELD
    _refused(_preflight(archive_of({"manifest.json": ZEROS})), "not_a_project_export", project_import.ProjectImportFailed)
    _refused(_preflight(archive_of({"manifest.json": b"[]"})), "not_a_project_export", project_import.ProjectImportFailed)


# ── Word documents: the knowledge base's and a release's ─────────────────────


def _document() -> bytes:
    import docx

    document, buffer = docx.Document(), io.BytesIO()
    document.add_heading("Scope", level=1)
    document.add_paragraph("Sign in and sign out.")
    document.save(buffer)
    return buffer.getvalue()


DOCUMENT = _document()
#: Every part python-docx wrote, asked of the file.
DOCUMENT_PARTS = zipfile.ZipFile(io.BytesIO(DOCUMENT)).namelist()

NOT_A_DOCX = "The document is not a valid .docx file"


def _refused_document(crafted: bytes) -> None:
    peak, refusal = peak_of(lambda: documents._extract_docx(crafted))
    assert isinstance(refusal, ConnectorFetchError) and str(refusal) == NOT_A_DOCX, refusal
    assert peak < BOUND, f"{peak / MB:.1f} MB were held by the knowledge connector"
    peak, refusal = peak_of(lambda: phases._docx_text(crafted))
    assert isinstance(refusal, phases.PrdInputError) and str(refusal) == PRD_BAD_DOCX, refusal
    assert peak < BOUND, f"{peak / MB:.1f} MB were held by the release phases"


def test_an_ordinary_document_is_still_read():
    assert documents._extract_docx(DOCUMENT) == "# Scope\n\nSign in and sign out."
    assert phases._docx_text(DOCUMENT) == "# Scope\nSign in and sign out."


@pytest.mark.parametrize("part", DOCUMENT_PARTS)
def test_a_document_part_that_holds_more_than_it_states_is_refused_before_it_is_unpacked(part):
    crafted = with_entry(DOCUMENT, part, ZEROS, stated=STATED)
    assert len(crafted) < 100_000
    _refused_document(crafted)


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_checksum_written_for_the_cut_document_does_not_hide_it(how):
    _refused_document(_holding_more(DOCUMENT, "word/document.xml", how))


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_a_document_part_packed_with_another_method_is_refused_unread(method):
    _refused_document(with_entry(DOCUMENT, "word/document.xml", ZEROS, UNBOUNDED_METHODS[method]))


def test_a_document_that_only_lists_parts_is_refused_before_they_are_listed():
    crafted = listing(100_000)
    peak, refusal = peak_of(lambda: documents._extract_docx(crafted))
    assert isinstance(refusal, ConnectorFetchError) and "parts and was not read" in str(refusal)
    assert peak < BOUND
    peak, refusal = peak_of(lambda: phases._docx_text(crafted))
    assert isinstance(refusal, phases.PrdInputError) and peak < BOUND


def test_a_document_that_is_honestly_too_large_keeps_its_own_sentence(monkeypatch):
    monkeypatch.setattr(documents, "MAX_DOCX_INFLATED_BYTES", HELD - 1)
    large = with_entry(DOCUMENT, "word/media/picture.bin", ZEROS)
    peak, refusal = peak_of(lambda: documents._extract_docx(large))
    assert isinstance(refusal, ConnectorFetchError) and "expands to more than" in str(refusal)
    assert peak < BOUND


# ── the pack verifier, and its copy in the CLI ───────────────────────────────


def _pack(data: bytes = b'{"decision": "go"}') -> bytes:
    manifest = {"files": [{"name": "decision.json", "sha256": hashlib.sha256(data).hexdigest()}]}
    return archive_of({"decision.json": data, "manifest.json": json.dumps(manifest).encode()})


def _verifiers():
    yield "server", verifier.verify_pack_bytes
    cli = pytest.importorskip("testlookup_cli.pack_verify")      # CI's backend job installs it; see the parity test
    yield "cli", cli.verify_pack_bytes


def _verified(raw: bytes) -> list[dict]:
    answers = []
    for where, verify in _verifiers():
        peak, answer = peak_of(lambda: verify(raw, recorded_manifest_sha256=None, public_keys={}))
        assert isinstance(answer, dict), (where, answer)
        assert peak < BOUND, f"{peak / MB:.1f} MB were held by the {where} verifier"
        answers.append(answer)
    shapes = [(a["result"], a["chain"], a["reason"], [(f["name"], f["status"], f["actual_sha256"]) for f in a["files"]])
              for a in answers]
    assert all(shape == shapes[0] for shape in shapes), shapes        # the two copies agree
    return answers


def test_an_ordinary_pack_verifies():
    answer = _verified(_pack())[0]
    assert (answer["result"], answer["chain"], answer["files_ok"]) == ("verified", "intact", 1)


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_pack_whose_manifest_holds_more_than_it_states_is_tampered_and_not_unpacked(how):
    answer = _verified(_holding_more(_pack(), "manifest.json", how))[0]
    assert (answer["result"], answer["chain"]) == ("tampered", "broken")
    assert answer["reason"] == verifier.REASON_MANIFEST_UNREADABLE


@pytest.mark.parametrize("how", sorted(HOLDS_MORE))
def test_a_listed_file_that_holds_more_than_it_states_is_a_changed_file(how):
    """Its checksum can be the one the manifest lists for the cut bytes: it is still not the file."""
    crafted = _holding_more(_pack(ZEROS[:STATED]), "decision.json", how)
    answer = _verified(crafted)[0]
    assert answer["result"] == "tampered"
    assert [(f["name"], f["status"], f["actual_sha256"]) for f in answer["files"]] == [("decision.json", "mismatch", None)]


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
def test_a_pack_entry_packed_with_another_method_is_not_read(method):
    manifest = with_entry(_pack(), "manifest.json", ZEROS, UNBOUNDED_METHODS[method], stated=STATED)
    assert _verified(manifest)[0]["reason"] == verifier.REASON_MANIFEST_UNREADABLE
    listed = with_entry(_pack(ZEROS), "decision.json", ZEROS, UNBOUNDED_METHODS[method])
    answer = _verified(listed)[0]
    assert answer["result"] == "tampered" and answer["files"][0]["status"] == "mismatch"
    unlisted = with_entry(_pack(), "notes.bin", ZEROS, UNBOUNDED_METHODS[method])
    answer = _verified(unlisted)[0]
    assert [(f["name"], f["status"], f["actual_sha256"]) for f in answer["files"]][-1] == ("notes.bin", "unexpected", None)
