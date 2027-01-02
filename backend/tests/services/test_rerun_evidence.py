from app.services.rerun_evidence import PREVIOUS_STATUS, previous_status, rerun_fields


def _result(status, previous=None, **kwargs):
    return {"status": status, **rerun_fields(previous, status, **kwargs)}


def test_sparse_updates_keep_reported_retry_evidence_without_inventing_a_failure():
    first = _result("PASSED", retry_count=3, is_flaky=True)
    again = _result("PASSED", first, retry_count=0, is_flaky=False)
    assert again == first
    assert previous_status(again["source_extensions"]) is None
    changed = _result("FAILED", again)
    assert changed["retry_count"] == 3
    assert previous_status(changed["source_extensions"]) == "PASSED"


def test_skip_and_unknown_neither_invent_a_retry_nor_erase_an_earlier_failure():
    prior = _result("FAILED")
    for status in ("SKIPPED", "UNKNOWN"):
        prior = _result(status, prior)
        assert not prior["retry_count"] and not prior["is_flaky_run"]
    assert not _result("FAILED", prior)["is_flaky_run"]
    passed = _result("PASSED", prior)
    assert passed["is_flaky_run"] and previous_status(passed["source_extensions"]) == "FAILED"


def test_producer_extensions_cannot_set_or_override_the_observed_status():
    extension = {PREVIOUS_STATUS: "BROKEN", "timing_tz": "assumed_utc"}
    first = _result("FAILED", extensions=extension)
    assert first["source_extensions"] == {"timing_tz": "assumed_utc"}
    changed = _result("PASSED", first, extensions=extension)
    assert changed["source_extensions"] == {PREVIOUS_STATUS: "FAILED", "timing_tz": "assumed_utc"}
    assert extension[PREVIOUS_STATUS] == "BROKEN"
