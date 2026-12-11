"""A rating answers with the id of the record it created.

``AIFeedback.id`` is a column default, so the object has no id until the
session flushes. ``submit_feedback`` built its response before anything had
flushed, and a rating that corrects nothing stages nothing else that would:
``POST /api/v1/feedback/{analysis_id}`` answered ``"feedback_id": "None"``.
A correction only got a real id when staging its history version happened to
flush. The same mistake is guarded for fix outcomes in
``tests/test_fix_outcome_endpoint.py``.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.models.postgres import FeedbackRating
from app.services import feedback_service


class _Session:
    """Gives a new row its id on flush, as the real session does. Never commits."""

    def __init__(self, analysis):
        self._analysis = analysis
        self.added = []
        self.flushes = 0

    async def execute(self, _statement):
        return SimpleNamespace(scalar_one_or_none=lambda: self._analysis)

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        self.flushes += 1
        for row in self.added:
            if row.id is None:
                row.id = uuid.uuid4()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rating",
    [FeedbackRating.CORRECT, FeedbackRating.PARTIALLY_CORRECT, FeedbackRating.INCORRECT],
)
async def test_a_rating_answers_with_the_id_of_its_record(rating):
    analysis = SimpleNamespace(
        id=uuid.uuid4(), test_case_id=uuid.uuid4(), routing_metadata={"analysis_mode": "llm"}
    )
    db = _Session(analysis)
    body = SimpleNamespace(
        rating=rating, corrected_category=None, corrected_root_cause=None, comment=None
    )
    viewer = SimpleNamespace(id=uuid.uuid4(), role="VIEWER")

    with patch.object(feedback_service, "_require_analysis_access", AsyncMock()):
        result = await feedback_service.submit_feedback(db, analysis.id, body, viewer)

    (row,) = db.added
    assert db.flushes == 1
    assert uuid.UUID(result["feedback_id"]) == row.id
    assert (row.analysis_id, row.user_id, row.rating) == (analysis.id, viewer.id, rating)
