"""Bounded, numbered evidence. Nothing from the repository is executed.

Keep text in memory. Evidence ranges are one-based, inclusive coordinates on
the specified side of a change, or within a source document. Never truncate a
function or split a redaction marker to fit a budget.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Literal

from app.services.change_functions import function_spans
from app.services.change_source import ChangedFile, FetchedChange, ignored_source_path
from app.services.untrusted_input import neutralise, scrub
from app.services.inline_input_vocab import UNTRUSTED_OPEN, UNTRUSTED_CLOSE

Kind = Literal[
    "title",
    "description",
    "ticket",
    "requirement",
    "knowledge",
    "added",
    "removed",
    "function",
    "test",
    "case",
]
INTENT = frozenset({"title", "description", "ticket", "requirement", "knowledge"})
_TICKET = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_]{1,49}-[0-9]{1,15})(?![A-Za-z0-9_])"
)
_HUNK = re.compile(r"^@@ -(\d{1,10})(?:,\d+)? \+(\d{1,10})(?:,\d+)? @@")
_MAX_ITEMS = 100
_MAX_CANDIDATES = 512
_MAX_ITEM_BYTES = 16_384


@dataclass(frozen=True, slots=True, repr=False)
class Piece:
    kind: Kind
    source: str
    text: str
    first: int = 1

    @property
    def last(self) -> int:
        return self.first + self.text.count("\n")

    @property
    def side(self) -> str | None:
        if self.kind == "removed":
            return "base"
        if self.kind in ("added", "function"):
            return "head"
        return None


@dataclass(frozen=True, slots=True)
class Omission:
    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class DraftContext:
    items: dict[str, Piece] = field(repr=False)
    omitted: tuple[Omission, ...]
    payload: str = field(repr=False)
    digest: str


def issue_keys(fetched: FetchedChange) -> tuple[str, ...]:
    """Only candidates. The deployment's connector and project scope decide access."""
    text = "\n".join((fetched.change.title, fetched.head_branch, fetched.description))
    return tuple(dict.fromkeys(match[1].upper() for match in _TICKET.finditer(text)))[
        :50
    ]


def _safe(value: str) -> str:
    return neutralise(scrub(value))


def _encode(key: str, piece: Piece) -> str:
    # The source (including any filename) is untrusted too. JSON encoding
    # keeps newlines, quotes and braces inside values. Escape markers before
    # adding the outer pair so a filename cannot end a data block.
    body = json.dumps(
        dict(
            id=key,
            type=piece.kind,
            source=neutralise(piece.source),
            first=piece.first,
            last=piece.last,
            side=piece.side,
            text=neutralise(piece.text),
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"{UNTRUSTED_OPEN}{body}{UNTRUSTED_CLOSE}"


def changed_pieces(item: ChangedFile) -> list[Piece]:
    """Separate old and new coordinates even when a hunk replaces a line."""
    before = after = 0
    result: list[Piece] = []
    pending: list[str] = []
    kind: Literal["removed", "added"] = "added"
    first = 0
    in_hunk = False

    def flush() -> None:
        if pending:
            if first > 0:
                result.append(Piece(kind, item.path, "\n".join(pending), first))
            pending.clear()

    for line in (item.patch or "").split("\n"):
        if match := _HUNK.match(line):
            flush()
            before, after = int(match[1]), int(match[2])
            in_hunk = True
        elif not in_hunk:
            continue
        elif line.startswith(("+", "-")):
            add = line.startswith("+")
            if not pending or add != (kind == "added"):
                flush()
                kind = "added" if add else "removed"
                first = after if add else before
            pending.append(line[1:])
            if add:
                after += 1
            else:
                before += 1
        elif line.startswith(" "):
            flush()
            before += 1
            after += 1
        elif not line.startswith("\\"):
            flush()
            in_hunk = False
            before = after = 0
    flush()
    return result


def _functions(
    item: ChangedFile, changes: list[Piece], gaps: list[Omission]
) -> list[Piece]:
    """Use source coordinates from the head blob. Do not guess an end line."""
    if not item.content:
        return []
    lines = item.content.split("\n")
    result: list[Piece] = []
    # Deeply nested blocks may all intersect the same changed line. Bound
    # overlapping copies as well as the size of the original blob.
    remaining = 2 * len(item.content)
    for start, end in function_spans(item.path, item.content):
        if any(
            c.kind == "added" and c.first <= end and c.last >= start for c in changes
        ):
            text = "\n".join(lines[start - 1 : end])
            remaining -= len(text)
            if remaining < 0 or len(result) >= _MAX_ITEMS:
                gaps.append(Omission(item.path, "function limit"))
                break
            result.append(Piece("function", item.path, text, start))
    return result


def build_context(
    fetched: FetchedChange,
    *,
    byte_budget: int,
    related: tuple[Piece, ...] = (),
    omitted: tuple[Omission, ...] = (),
) -> DraftContext:
    """Caller reserves instructions, framing and output before setting this byte cap."""
    if byte_budget <= 0:
        raise ValueError("No model input capacity remains")
    change = fetched.change
    intent = [Piece("title", "title", change.title)]
    if fetched.description:
        intent.append(Piece("description", "description", fetched.description))
    intent.extend(c for c in related if c.kind in INTENT)
    code: list[Piece] = []
    nearby: list[Piece] = []
    gaps = list(omitted)
    if fetched.unlisted_files:
        gaps.append(Omission("files", f"provider limit ({fetched.unlisted_files})"))
    for file in fetched.files:
        reason = file.omitted or ignored_source_path(file.path)
        if reason:
            gaps.append(Omission(file.path, reason))
            continue
        if len(code) >= _MAX_CANDIDATES:
            gaps.append(Omission(file.path, "change limit"))
            continue
        changes = changed_pieces(file)
        if not changes:
            gaps.append(Omission(file.path, "no numbered changes"))
            continue
        slots = _MAX_CANDIDATES - len(code)
        code.extend(changes[:slots])
        if len(changes) > slots:
            gaps.append(Omission(file.path, "change limit"))
        nearby.extend(_functions(file, changes[:slots], gaps))
    nearby.extend(c for c in related if c.kind not in INTENT)
    selected: dict[str, Piece] = {}
    parts: list[str] = []
    remaining = byte_budget
    for raw in (*intent, *code, *nearby):
        if len(parts) >= _MAX_ITEMS or remaining < 32:
            gaps.append(Omission(raw.source, "context limit"))
            continue
        source = scrub(raw.source)
        # Keep scrubbed source punctuation for human evidence, including
        # decorators. Only the model sees the marker-neutralised spelling.
        text = scrub(raw.text)
        if not text.strip() or not source or text.count("\n") != raw.text.count("\n"):
            gaps.append(Omission(raw.source, "empty or redacted"))
            continue
        piece = Piece(raw.kind, source, text, raw.first)
        key = f"E{len(parts) + 1}"
        encoded = _encode(key, piece)
        width = len(encoded.encode()) + int(bool(parts))
        if width > remaining or width > _MAX_ITEM_BYTES:
            gaps.append(Omission(raw.source, "context limit"))
            continue
        selected[key] = piece
        parts.append(encoded)
        remaining -= width
    payload = "\n".join(parts)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    safe_gaps = tuple(Omission(_safe(g.source), g.reason) for g in dict.fromkeys(gaps))
    return DraftContext(selected, safe_gaps, payload, digest)
