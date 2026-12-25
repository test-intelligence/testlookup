from __future__ import annotations

import uuid

import pytest

from app.services.retention_service import _published_report_artifact_ids


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, length):
        batch, self.rows = self.rows[:length], self.rows[length:]
        return batch


class _Collection:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error

    def find(self, *_args):
        if self.error:
            raise self.error
        return _Cursor(self.rows)


class _Mongo:
    def __init__(self, collection):
        self.collection = collection

    def __getitem__(self, _name):
        return self.collection


@pytest.mark.asyncio
async def test_published_report_artifact_references_are_protected():
    artifact_id = uuid.uuid4()
    other_id = uuid.uuid4()
    mongo = _Mongo(_Collection([
        {
            "decision_intelligence": {
                "claims": [{"evidence": [{"artifact_id": str(artifact_id)}]}],
                "evidence_ids": [str(other_id)],
            }
        }
    ]))

    result = await _published_report_artifact_ids(
        mongo,
        uuid.uuid4(),
        [artifact_id, other_id],
    )

    assert result == {artifact_id, other_id}


@pytest.mark.asyncio
@pytest.mark.parametrize("place", [0, 499, 500, 1_000, 1_249])
async def test_a_report_protects_its_evidence_wherever_it_stands_in_the_list(place):
    """The reports are read in batches of 500, and all of them are read."""
    cited, unused = uuid.uuid4(), uuid.uuid4()
    reports = [{"verification": {}} for _ in range(1_250)]
    reports[place] = {"verification": {"checks": [{"evidence": {"type": "artifact", "id": str(cited)}}]}}

    protected = await _published_report_artifact_ids(_Mongo(_Collection(reports)), uuid.uuid4(), [cited, unused])

    assert protected == {cited}


@pytest.mark.asyncio
async def test_report_reference_scan_failure_protects_all_candidates():
    artifact_ids = [uuid.uuid4(), uuid.uuid4()]
    mongo = _Mongo(_Collection(error=RuntimeError("mongo unavailable")))

    result = await _published_report_artifact_ids(
        mongo,
        uuid.uuid4(),
        artifact_ids,
    )

    assert result == set(artifact_ids)
