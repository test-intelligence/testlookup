"""What is stored of an AI evidence payload: its bounds, its links and what it refuses (``evidence_sanitizer``).

The payload comes from model output and from tool answers, so its size and shape are not ours. Header fields
have their test in ``test_evidence_sanitizer.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest

from app.services.evidence_sanitizer import (
    MAX_PERSISTED_PAYLOAD_DEPTH,
    MAX_PERSISTED_PAYLOAD_ITEMS,
    MAX_PERSISTED_STRING_CHARS,
    sanitize_persistence_payload,
    sanitize_reference_text,
)

NOTHING = {"redacted_strings": 0, "truncated_strings": 0, "omitted_items": 0}


def counted(**changes: int) -> dict[str, int]:
    return {**NOTHING, **changes}


def test_an_ordinary_payload_is_stored_as_it_is():
    payload = {
        "run": uuid.UUID(int=7), "at": datetime(2026, 11, 2, tzinfo=timezone.utc), "day": date(2026, 11, 2),
        "score": 0.5, "count": 0, "ok": False, "note": "", "nothing": None, "steps": ["one", {"n": 2}],
    }
    stored, stats = sanitize_persistence_payload(payload)
    assert stored == payload and stored is not payload
    assert stats.as_dict() == NOTHING
    assert sanitize_persistence_payload(("a", "b"))[0] == ["a", "b"]


def test_a_long_text_is_cut_at_the_limit_and_counted():
    fits, cut = "x" * MAX_PERSISTED_STRING_CHARS, "y" * (MAX_PERSISTED_STRING_CHARS + 1)

    stored, stats = sanitize_persistence_payload({"log": fits, "trace": cut, "artifact_url": cut})

    assert stored == {"log": fits, "trace": cut[:-1], "artifact_url": cut[:-1]}
    assert stats.as_dict() == counted(truncated_strings=2)


def nested(levels: int) -> dict:
    value: object = "bottom"
    for _ in range(levels):
        value = {"in": value}
    return value  # type: ignore[return-value]


def test_a_payload_nested_too_deep_ends_in_a_marker():
    deepest = nested(MAX_PERSISTED_PAYLOAD_DEPTH)
    assert sanitize_persistence_payload(deepest)[0] == deepest

    stored, stats = sanitize_persistence_payload(nested(MAX_PERSISTED_PAYLOAD_DEPTH + 1))

    for _ in range(MAX_PERSISTED_PAYLOAD_DEPTH + 1):
        stored = stored["in"]
    assert stored == "[TRUNCATED_DEPTH]"
    assert stats.as_dict() == counted(omitted_items=1)


def test_all_lists_and_objects_of_a_payload_share_one_allowance():
    """Many small lists are as heavy as one long one, so the limit is over the whole payload."""
    limit = MAX_PERSISTED_PAYLOAD_ITEMS
    exactly = {"rows": list(range(limit - 1))}
    assert sanitize_persistence_payload(exactly) == (exactly, type(sanitize_persistence_payload([])[1])())

    stored, stats = sanitize_persistence_payload({"rows": list(range(limit + 1)), "summary": "late", "more": 1})

    assert stored == {"rows": list(range(limit - 1))}, "what does not fit is left out, not cut in the middle"
    assert stats.as_dict() == counted(omitted_items=4)


# ── Links ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("sent", "stored"), [
    ("HTTPS://CI.acme.test:8443/job/7?page=2#top", "https://ci.acme.test:8443/job/7"),
    ("https://ci.acme.test/job/7", "https://ci.acme.test/job/7"),
    ("s3://reports/run-7/log.txt?versionId=3", "s3://reports/run-7/log.txt?versionId=3"),
    ("see the build page", "see the build page"),
    ("http://[broken/job", "http://[broken/job"),
    ("http://ci.acme.test:port/job?x=1", "http://ci.acme.test:port/job?x=1"),
], ids=["port kept, query dropped", "plain", "a storage key", "no address", "bad host", "bad port"])
def test_a_link_keeps_its_place_and_loses_its_query(sent, stored):
    for field in ("artifact_uri", "Report-URL", "reference"):
        payload, stats = sanitize_persistence_payload({field: sent, "list": [sent]})
        assert payload[field] == stored
        assert stats.redacted_strings >= int(sent != stored)
    assert sanitize_persistence_payload({"reference_urls": [sent]})[0] == {"reference_urls": [stored]}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: sanitize_reference_text redacts first, and the [REDACTED] marker this leaves in the host part "
    "makes urlsplit raise, so a link with a sign-in keeps its whole query (a signature, an access key)"))
@pytest.mark.parametrize("sign_in", ["reader:word", "reader"])
def test_a_link_with_a_sign_in_loses_it_and_its_query_too(sign_in):
    stored, changed, _cut = sanitize_reference_text(f"https://{sign_in}@ci.acme.test/job/7?sig=a1b2#top", limit=500)
    assert (stored, changed) == ("https://ci.acme.test/job/7", True)


def test_a_link_is_cut_after_it_was_cleaned():
    link = "https://ci.acme.test/" + "a" * 30
    assert sanitize_reference_text(link + "?q=" + "b" * 500, limit=len(link)) == (link, True, False)
    assert sanitize_reference_text(link, limit=25) == (link[:25], False, True)


# ── Fields that are never stored, payloads that are refused ───────────────


def test_a_field_named_like_a_credential_loses_its_whole_value():
    stored, stats = sanitize_persistence_payload({
        "password": {"value": "word", "hint": "pet"}, "apiKey": ["a", "b"], "token_count": 12, "password_changed": True,
    })
    assert stored == {"password": "[REDACTED]", "apiKey": "[REDACTED]", "token_count": 12, "password_changed": True}
    assert stats.as_dict() == counted(redacted_strings=2)


@pytest.mark.parametrize(("payload", "said"), [
    ({"rows": {7: "x"}}, "keys must be strings"),
    ({"rows": {"a", "b"}}, "unsupported durable evidence type: set"),
    ([b"raw"], "unsupported durable evidence type: bytes"),
    (object(), "unsupported durable evidence type: object"),
])
def test_what_cannot_be_checked_is_refused_not_stored(payload, said):
    with pytest.raises(TypeError, match=said):
        sanitize_persistence_payload(payload)
