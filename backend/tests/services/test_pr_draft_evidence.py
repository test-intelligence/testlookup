"""Only a verified change to cited case lines should raise a new alert."""

from hashlib import sha256
from uuid import uuid4

import pytest

from app.models.postgres import GenerationChangeEvidence as Evidence
from app.services.change_source import ChangedFile
from app.services.pr_draft_context import build_context
from app.services.pr_draft_evidence import FreshEvidence
from tests.services.test_pr_draft_context import example


def citation(text="    return 2", **changes):
    return Evidence(
        **(
            dict(
                case_id=uuid4(),
                kind="added",
                first_line=4,
                last_line=4,
                source="cart.py",
                side="head",
                scope="case",
                excerpt=text,
                excerpt_hash=sha256(text.encode()).hexdigest(),
            )
            | changes
        )
    )


def fresh(file):
    source = example(files=(file,))
    return FreshEvidence(build_context(source, byte_budget=100), source, {"cart.py"})


def test_full_file_comparison_tracks_changes_reverts_and_moved_lines_outside_prompt():
    row = citation()
    file = example().files[0]
    shifted = file.model_copy(update={"content": "# moved\n" + file.content})
    assert not fresh(shifted).observe(row)
    updated = file.model_copy(
        update={"content": file.content.replace("return 2", "return 42")}
    )
    assert fresh(updated).observe(row)
    assert row.last_observed_hash == sha256(b"    return 42").hexdigest()
    assert not fresh(updated).observe(row)
    assert fresh(file).observe(row)
    assert row.last_observed_hash == row.excerpt_hash
    assert not fresh(file).observe(row)
    assert row.excerpt == "    return 2"


@pytest.mark.parametrize(
    "changes",
    [
        {"scope": "behaviour"},
        {"snapshot_id": uuid4()},
        {"excerpt_hash": None},
        {"excerpt_hash": "c" * 64},
        {"source": "other.py"},
    ],
)
def test_unaccepted_unverified_or_unrelated_lines_are_never_flagged(changes):
    row = citation("previous", **changes)
    assert not fresh(example().files[0]).observe(row)
    assert row.last_observed_hash is None


def test_deletion_is_distinct_from_omitted_and_unknown_files():
    row = citation()
    assert not fresh(ChangedFile(path="cart.py", omitted="excluded")).observe(row)
    assert not fresh(
        ChangedFile(path="cart.py", patch="@@ -10 +10 @@\n+unrelated")
    ).observe(row)
    assert fresh(ChangedFile(path="cart.py", patch="@@ -1,4 +0,0 @@\n-old")).observe(
        row
    )
    assert row.last_observed_hash == sha256(b"").hexdigest()


def test_old_and_new_sides_do_not_supply_each_others_lines():
    row = citation(kind="removed", side="base")
    assert fresh(example().files[0]).observe(row)
    assert row.last_observed_hash == sha256(b"    return 1").hexdigest()


def test_only_the_cited_lines_in_document_evidence_count():
    row = citation(
        "before",
        kind="description",
        source="description",
        side=None,
        first_line=2,
        last_line=2,
    )

    def document(description):
        source = example(description=description)
        return FreshEvidence(build_context(source, byte_budget=5000), source, set())

    assert not document("not cited\nbefore\nafter").observe(row)
    assert document("not cited\nchanged\nafter").observe(row)
