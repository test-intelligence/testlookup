"""Issue 637: the two timing helpers that five report parsers share, tested directly."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.parser_timing import epoch_ms, set_case_timing
from app.services.report_timings import TIMING_SOURCE_DERIVED, TIMING_SOURCE_REPORT, WORKER_ID_MAX_CHARS

AT = datetime(2026, 10, 14, 10, 0, 0, tzinfo=timezone.utc)
AT_MS = 1_791_972_000_000


def test_a_key_without_a_value_is_left_out():
    assert set_case_timing({"name": "t"}, started_at=AT, call_ms=0) == {
        "name": "t", "started_at": AT, "call_ms": 0, "timing_source": TIMING_SOURCE_REPORT,
    }


def test_nothing_to_say_adds_no_source():
    assert set_case_timing({"name": "t"}, source=TIMING_SOURCE_DERIVED) == {"name": "t"}


def test_the_source_is_the_one_given_and_the_dict_is_the_same_one():
    case: dict = {}
    assert set_case_timing(case, teardown_ms=5, source=TIMING_SOURCE_DERIVED) is case
    assert case == {"teardown_ms": 5, "timing_source": "derived"}


@pytest.mark.parametrize("worker_id, stored", [
    (0, "0"),
    (" gw1 ", "gw1"),
    ("w" * (WORKER_ID_MAX_CHARS + 6), "w" * 64),
])
def test_a_worker_id_is_stored_as_text(worker_id, stored):
    assert set_case_timing({}, worker_id=worker_id) == {"worker_id": stored, "timing_source": TIMING_SOURCE_REPORT}


@pytest.mark.parametrize("worker_id", [True, False, "   ", None])
def test_what_is_no_worker_id_is_ignored(worker_id):
    assert set_case_timing({}, worker_id=worker_id) == {}


@pytest.mark.parametrize("value, ms", [
    ("2026-10-14T10:00:00Z", AT_MS),
    (datetime(2026, 10, 14, 10, 0, 0), AT_MS),  # no zone: read as UTC
    (AT_MS // 1000, AT_MS),                     # epoch seconds
    (AT_MS + 7, AT_MS + 7),
    (None, None),
    ("yesterday", None),
    (1000, None),                               # a number before the year 2000 is no epoch
])
def test_epoch_ms(value, ms):
    assert epoch_ms(value) == ms
