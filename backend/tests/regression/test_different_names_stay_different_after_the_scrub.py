"""Issue 1011: two tests, or two builds, with different names are never stored under one name.

The label scrub turned a test named by a digest, a generated 64-character id and a build labelled
with its commit SHA into the same ``[REDACTED]``. Five tests of one upload had one stored name, and
two builds of a job had one run identity. The credential still has to go: names reach Jira, e-mail
and webhooks. So a changed name keeps a tag of what was uploaded, and the upload says how many
names it changed.

``tests/integration/test_uploaded_names_postgres.py`` does the same through a real database.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings
from app.services import ingestion_pipeline
from app.services.ingestion_sanitization import display_names, scrub_run_label
from app.services.testng_parser import parse_testng_xml

#: The names of the issue. The first five came back as fewer than five names.
NAMES = [
    "test_param_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0",
    "test_sha_da39a3ee5e6b4b0d3255bfef95601890afd80709",
    "x" * 64,
    "n" * 120,
    "n" * 300,
    "test_checkout[order-3f9a2c1b7d4e4f8a9b0c1d2e3f4a5b6c]",
    "test_uuid_550e8400-e29b-41d4-a716-446655440000",
    "y" * 33,
]
REPORT = (
    '<?xml version="1.0"?><testsuites><testsuite name="names" tests="8">'
    + "".join(f'<testcase classname="N" name="{name}" time="0.1"/>' for name in NAMES)
    + "</testsuite></testsuites>"
)


def _stored(name: str) -> str:
    return display_names({"test_name": name})["test_name"]


def test_every_name_of_the_report_is_stored_as_its_own_name():
    parsed = [case["test_name"] for case in parse_testng_xml(REPORT, str(uuid.uuid4()))]
    assert parsed == NAMES

    stored = [_stored(name) for name in parsed]
    assert len(set(stored)) == len(NAMES), stored
    # The ones that do not look like a key are stored exactly as sent.
    assert stored[5:] == NAMES[5:]


def test_two_builds_labelled_with_their_commit_are_two_runs():
    one, two = "da39a3ee5e6b4b0d3255bfef95601890afd80709", "0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33"
    identities = {
        ingestion_pipeline.build_ingestion_identity(
            project_id=uuid.UUID(int=1), build_number=scrub_run_label(sha), jenkins_job="payments/nightly",
        )
        for sha in (one, two)
    }
    assert len(identities) == 2
    # The same build uploaded again is still the same run.
    assert scrub_run_label(one) == scrub_run_label(one)


def test_the_tag_does_not_bring_the_credential_back_and_is_stable():
    name = "test_login[https://ci-bot:" + "hunter2" + "@ci.example/job]"
    stored = _stored(name)

    assert "hunter2" not in stored
    assert stored != _stored(name.replace("hunter2", "hunter3"))
    assert _stored(stored) == stored, "scrubbing a stored name again must not change it"


def test_the_tag_cannot_be_used_to_test_guesses(monkeypatch):
    """A plain hash of a name with a short password in it would confirm a guess offline."""
    name = "test_login[https://ci-bot:" + "hunter2" + "@ci.example/job]"
    before = _stored(name)
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "another-deployment-" + "k" * 40)
    assert _stored(name) != before


def test_a_changed_label_still_fits_its_column():
    """``build_number`` holds 100 characters; a mask can be longer than what it replaces."""
    label = "https://ci-bot:" + "abcd" + "@ci.example/" + "job/" * 17 + "a"
    assert len(label) == 100
    stored = scrub_run_label(label)
    assert len(stored) <= 100 and "abcd" not in stored
    assert scrub_run_label(stored) == stored


# ── the upload says so ───────────────────────────────────────────────────────


class _Savepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def _ingest(names: list[str]) -> SimpleNamespace:
    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    empty.scalar_one_or_none.return_value = None
    db = SimpleNamespace(
        add=MagicMock(), flush=AsyncMock(), execute=AsyncMock(return_value=empty),
        begin_nested=lambda: _Savepoint(),
    )
    run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), status=None)
    cases = [{"test_name": name, "class_name": "N", "suite_name": "names", "status": "passed"} for name in names]
    accepted = await ingestion_pipeline.ingest_test_results(db, run, cases)
    assert accepted == len(names), run.ingestion_rejection_reasons
    return run


@pytest.mark.asyncio
async def test_the_upload_result_counts_the_names_it_changed():
    from app.worker.tasks import _summarize_upload

    run = await _ingest(NAMES)
    assert run._ingestion_names_changed == 5

    def summary(**extra):
        return _summarize_upload(ingested=8, attempted=8, rejected=0, status_counts={"PASSED": 8}, **extra)

    assert summary(names_changed=run._ingestion_names_changed)["names_changed"] == 5
    assert summary()["complete"] is True and "names_changed" not in summary()


@pytest.mark.asyncio
async def test_an_ordinary_upload_changes_no_name():
    assert (await _ingest(NAMES[5:]))._ingestion_names_changed == 0
