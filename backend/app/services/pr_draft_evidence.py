"""Compare accepted citations against pinned, scrubbed source lines in memory."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict

from app.models.postgres import GenerationChangeEvidence as Evidence
from app.services.change_source import FetchedChange, ignored_source_path
from app.services.pr_draft_context import DraftContext, Piece, changed_pieces
from app.services.pr_draft_decisions import verified
from app.services.untrusted_input import scrub


class FreshEvidence:
    """Missing or excluded sources are unknown, never proof of a change."""

    def __init__(
        self, context: DraftContext, fetched: FetchedChange | None, paths: set[str]
    ):
        self.pieces: dict[tuple[str, str], list[Piece]] = defaultdict(list)
        self.complete: dict[str, str] = {}
        for item in context.items.values():
            self.pieces[item.kind, item.source].append(item)
        if not fetched:
            return
        for file in fetched.files:
            if file.omitted or ignored_source_path(file.path):
                continue
            path = scrub(file.path)
            if path not in paths:
                continue
            # A complete blob also covers unchanged lines outside this diff
            # and changes omitted from the model's shorter context.
            if file.content is not None:
                text = scrub(file.content)
                if text.count("\n") == file.content.count("\n"):
                    self.complete[path] = text
            elif re.match(r"^@@ -1(?:,\d+)? \+0,0 @@", file.patch or ""):
                self.complete[path] = ""
            for change in changed_pieces(file):
                text = scrub(change.text)
                if text.count("\n") == change.text.count("\n"):
                    self.pieces[change.kind, path].append(
                        Piece(change.kind, path, text, change.first)
                    )

    def observe(self, row: Evidence) -> bool:
        """Preserve the signed-off excerpt. Remember only the last comparable digest."""
        if row.scope != "case" or row.snapshot_id is not None or not verified(row):
            return False
        pieces = self.pieces[row.kind, row.source]
        complete = row.side == "head" and row.source in self.complete
        if complete:
            pieces = [Piece("function", row.source, self.complete[row.source])]
        if not pieces:
            return False
        # Adding lines above an intact citation does not invalidate it.
        if any(f"\n{row.excerpt}\n" in f"\n{piece.text}\n" for piece in pieces):
            digest = row.excerpt_hash
        else:
            current = next(
                (
                    item
                    for item in pieces
                    if item.first <= row.first_line and row.last_line <= item.last
                ),
                None,
            )
            if (
                current is None
                and not complete
                and row.kind in {"added", "function", "removed"}
            ):
                return False
            # The end of a complete source may have been deleted.
            current = current or pieces[0]
            lines = current.text.split("\n")
            excerpt = "\n".join(
                lines[
                    row.first_line - current.first : row.last_line - current.first + 1
                ]
            )
            digest = hashlib.sha256(excerpt.encode()).hexdigest()
        if (row.last_observed_hash or row.excerpt_hash) == digest:
            return False
        row.last_observed_hash = digest
        return True
