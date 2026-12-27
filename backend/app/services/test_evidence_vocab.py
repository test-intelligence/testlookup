"""Files on a test plan run's result: their types, limits and words (TM-5 X4). Pure: no session, no I/O.

A type is known by the file's extension and checked against its first bytes,
so a renamed program is refused. Types a browser would run (HTML, SVG) are not
taken. Every file is sent back as a download, never shown in a page of its own.
"""
from __future__ import annotations

import re
from typing import Callable, Mapping, Optional
from urllib.parse import quote

#: The most files one result holds.
FILES_MAX = 10
NAME_MAX = 200
#: Every file's key starts with this, then its project: ``test-evidence/<project>/<file>``.
PREFIX = "test-evidence/"
#: A stored file no row names is removed once it is this old (an upload in progress has no row yet).
ORPHAN_HOURS = 24


def project_prefix(project_id: object) -> str:
    return f"{PREFIX}{project_id}/"


def _starts(*heads: bytes) -> Callable[[bytes], bool]:
    return lambda content: content.startswith(heads)


def _webp(content: bytes) -> bool:
    return content[:4] == b"RIFF" and content[8:12] == b"WEBP"


def _text(content: bytes) -> bool:
    """Text has no NUL byte, unless it is UTF-16, which says so in its first two."""
    return content.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\0" not in content


def _pdf(content: bytes) -> bool:
    return b"%PDF-" in content[:1024]


_JPEG = ("image/jpeg", _starts(b"\xff\xd8\xff"))
_LOG = ("text/plain", _text)
#: extension -> (media type, whether the content is one)
TYPES: Mapping[str, tuple[str, Callable[[bytes], bool]]] = {
    "png": ("image/png", _starts(b"\x89PNG\r\n\x1a\n")),
    "jpg": _JPEG,
    "jpeg": _JPEG,
    "gif": ("image/gif", _starts(b"GIF87a", b"GIF89a")),
    "webp": ("image/webp", _webp),
    "pdf": ("application/pdf", _pdf),
    "txt": _LOG,
    "log": _LOG,
    "csv": ("text/csv", _text),
    "json": ("application/json", _text),
    "xml": ("application/xml", _text),
    "har": ("application/json", _text),
    "zip": ("application/zip", _starts(b"PK\x03\x04")),
    "mp4": ("video/mp4", lambda content: content[4:8] == b"ftyp"),
    "webm": ("video/webm", _starts(b"\x1a\x45\xdf\xa3")),
}

RESULT_NOT_FOUND = "This result is not in the run."
FILE_NOT_FOUND = "This file is no longer attached to the result."
FILE_UNREADABLE = "The file could not be read from storage. Try again later."
CLOSED_NO_FILES = "\"{name}\" is closed, so the files of its results cannot change."
EMPTY = "\"{file}\" is empty."
TOO_LARGE = "\"{file}\" is larger than {limit}, the limit for one file."
TYPE_NOT_ALLOWED = "\"{file}\" cannot be attached. Attach an image, a video, a PDF, a ZIP or a text file: {types}."
NOT_WHAT_IT_SAYS = "\"{file}\" is not a {extension} file."
TOO_MANY = "This result already has {limit} files, the most it can hold."
SCANNER_DOWN = "The malware scanner did not answer, so \"{file}\" was not attached. Try again in a few minutes."
MALWARE = "The malware scanner found {signature} in \"{file}\", so it was not attached."
NOT_STORED = "\"{file}\" could not be stored. Try again later."
NOT_YOURS = "Only the person who attached this file, a QA engineer or a QA lead can remove it."

_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def clean_name(raw: Optional[str]) -> str:
    """The file's own name: no folders, no control or direction characters, at most 200 characters, its extension kept."""
    name = _UNSAFE.sub("", re.split(r"[\\/]", raw or "")[-1]).strip() or "file"
    if len(name) <= NAME_MAX:
        return name
    stem, dot, extension = name.rpartition(".")
    if not dot or len(extension) > 10:
        return name[:NAME_MAX]
    return f"{stem[:NAME_MAX - len(extension) - 1]}.{extension}"


def extension_of(name: str) -> str:
    return name.rpartition(".")[2].lower() if "." in name else ""


def allowed_types() -> str:
    return ", ".join(sorted(TYPES))


def size_text(size: int) -> str:
    """25 MB, 512 KB: what the page says too."""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f}".removesuffix(".0") + " MB"
    return f"{max(1, round(size / 1024))} KB"


def attachment_header(name: str) -> str:
    """``Content-Disposition`` for a download called ``name``, whatever letters it is written in."""
    plain = re.sub(r"[^A-Za-z0-9 ._()+-]", "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"
