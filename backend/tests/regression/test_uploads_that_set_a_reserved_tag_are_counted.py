"""An upload that tries to set a server-only tag is counted.

``quarantined`` on a stored result sets a failure aside from the release gate.
Only the server writes it, for tests under an approved quarantine, and the
ingestion sanitiser removes it from every uploaded result. That removal was
silent: nothing told an operator that a pipeline was sending the tag, which is
either a misconfigured reporter or an attempt to exempt its own failures.

``testlookup_ingest_reserved_tags_stripped_total{transport}`` counts each
removed tag where the upload arrives (report ingestion, the live stream). The
read paths run the same sanitiser over stored data and do not count again.
"""
from __future__ import annotations

import inspect

import pytest

from app.core.metrics import ingest_reserved_tags_stripped_total as counter
from app.services import ingestion, stream_service
from app.services.ingestion_sanitization import (
    count_server_only_tags,
    record_stripped_server_only_tags,
    sanitize_test_result_payload,
)


def _value(transport: str) -> float:
    return counter.labels(transport=transport)._value.get()


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["smoke", "quarantined"], 1),
        (["Quarantined", " QUARANTINED ", "quarant ined"], 3),
        (("quarantined",), 1),
        (["smoke", "regression"], 0),
        ([], 0),
        (None, 0),
        ("quarantined", 0),   # not a list: the sanitiser leaves it alone too
        ([{"quarantined": True}, 7], 0),
    ],
)
def test_only_the_server_only_markers_are_counted(tags, expected):
    assert count_server_only_tags(tags) == expected


@pytest.mark.parametrize("transport", ["file", "live"])
def test_each_removed_tag_adds_one_for_its_transport(transport):
    before = _value(transport)
    assert record_stripped_server_only_tags({"test_name": "t", "tags": ["a", "quarantined", "QUARANTINED"]}, transport) == 2
    assert _value(transport) == before + 2


def test_an_ordinary_result_counts_nothing():
    before = (_value("file"), _value("live"))
    assert record_stripped_server_only_tags({"test_name": "t", "tags": ["smoke"]}, "file") == 0
    assert record_stripped_server_only_tags({"test_name": "t"}, "live") == 0
    assert record_stripped_server_only_tags(["not", "a", "mapping"], "live") == 0
    assert (_value("file"), _value("live")) == before


def test_sanitising_alone_does_not_count():
    """The read paths call the sanitiser over stored data; only the upload edges count."""
    before = (_value("file"), _value("live"))
    out = sanitize_test_result_payload({"test_name": "t", "tags": ["smoke", "quarantined"]})
    assert out["tags"] == ["smoke"]
    assert (_value("file"), _value("live")) == before


def test_both_series_exist_before_the_first_attempt():
    names = {sample.labels["transport"] for metric in counter.collect() for sample in metric.samples
             if sample.name.endswith("_total")}
    assert names == {"file", "live"}


def test_the_two_upload_edges_count_before_they_sanitise():
    file_edge = inspect.getsource(ingestion)
    live_edge = inspect.getsource(stream_service)
    for source, call in ((file_edge, 'record_stripped_server_only_tags(case_data, "file")'),
                         (live_edge, 'record_stripped_server_only_tags(event_dict, "live")')):
        assert source.count(call) == 1
        after = source.split(call, 1)[1]
        assert "sanitize_test_result_payload(" in after.split("\n", 2)[1]
