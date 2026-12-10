"""EXEC-01: the two small timing helpers the JSON / Robot parsers share, tested on their own.

``set_case_timing()`` decides which timing keys a result dict gets; ``epoch_ms()`` converts a report clock to
the millisecond unit ``test_steps.start_ms`` stores. The parser suites only exercise them through whole reports,
so these tests pin the rules directly: a key with no value is absent (never ``None``), a boolean or blank worker id
is not a worker, the worker id is cut to its column width, and the numeric-epoch 2000 floor does not apply to a
``datetime`` or ISO text.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.parser_timing import epoch_ms, set_case_timing
from app.services.report_timings import (
    CASE_TIMING_SOURCE_KEY,
    TIMING_SOURCE_DERIVED,
    TIMING_SOURCE_REPORT,
    WORKER_ID_MAX_CHARS,
)

#: The clock the tests below name: an aware UTC datetime and its epoch milliseconds.
AT = datetime(2026, 10, 14, 10, 0, 1, tzinfo=timezone.utc)
AT_MS = 1_791_972_001_000


def test_a_key_with_no_value_is_left_out_never_stored_as_none():
    case = set_case_timing(
        {"duration_ms": 10},
        started_at=None,
        finished_at=None,
        setup_ms=None,
        call_ms=None,
        teardown_ms=None,
        worker_id=None,
    )
    assert case == {"duration_ms": 10}
    assert CASE_TIMING_SOURCE_KEY not in case


def test_timing_source_is_stamped_only_when_a_key_was_added():
    assert set_case_timing({}) == {}
    assert set_case_timing({}, call_ms=0) == {
        "call_ms": 0,
        CASE_TIMING_SOURCE_KEY: TIMING_SOURCE_REPORT,
    }
    assert set_case_timing({}, teardown_ms=5, source=TIMING_SOURCE_DERIVED) == {
        "teardown_ms": 5,
        CASE_TIMING_SOURCE_KEY: TIMING_SOURCE_DERIVED,
    }


@pytest.mark.parametrize("worker_id", [True, False])
def test_a_boolean_is_not_a_worker_id(worker_id):
    assert set_case_timing({}, worker_id=worker_id) == {}


@pytest.mark.parametrize("worker_id", ["", "   ", "\t\n"])
def test_a_blank_worker_id_is_not_stored(worker_id):
    assert set_case_timing({}, worker_id=worker_id) == {}


def test_a_long_worker_id_is_cut_to_the_column_width():
    case = set_case_timing({}, worker_id=" " + "w" * (WORKER_ID_MAX_CHARS + 10) + " ")
    assert case["worker_id"] == "w" * WORKER_ID_MAX_CHARS
    assert len(case["worker_id"]) == 64  # test_cases.worker_id is VARCHAR(64)
    assert case[CASE_TIMING_SOURCE_KEY] == TIMING_SOURCE_REPORT


def test_a_zero_worker_id_is_kept_as_text():
    assert set_case_timing({}, worker_id=0) == {
        "worker_id": "0",
        CASE_TIMING_SOURCE_KEY: TIMING_SOURCE_REPORT,
    }


def test_the_function_returns_the_dict_it_was_given():
    case = {"test_name": "t"}
    returned = set_case_timing(case, started_at=AT)
    assert returned is case
    assert case == {
        "test_name": "t",
        "started_at": AT,
        CASE_TIMING_SOURCE_KEY: TIMING_SOURCE_REPORT,
    }


@pytest.mark.parametrize("value", [None, "", "not a time"])
def test_epoch_ms_is_none_when_the_timestamp_is_unreadable(value):
    assert epoch_ms(value) is None


def test_epoch_ms_reads_an_iso_clock_ending_in_z():
    assert epoch_ms("2026-10-14T10:00:01Z") == AT_MS
    assert epoch_ms("2026-10-14T10:00:01.250Z") == AT_MS + 250


def test_epoch_ms_reads_a_naive_datetime_as_utc():
    assert epoch_ms(datetime(2026, 10, 14, 10, 0, 1)) == AT_MS


def test_epoch_ms_scales_a_ten_digit_second_epoch():
    assert epoch_ms(1_791_972_001) == AT_MS
    assert epoch_ms("1791972001") == AT_MS
    assert epoch_ms(AT_MS) == AT_MS  # already milliseconds: not scaled


@pytest.mark.parametrize("value", [1000, "1000"])
def test_a_numeric_epoch_before_2000_is_refused(value):
    assert epoch_ms(value) is None


def test_the_2000_floor_does_not_apply_to_a_datetime_or_iso_text():
    assert epoch_ms(datetime(1970, 1, 1)) == 0
    assert epoch_ms("1970-01-01T00:00:00Z") == 0
