"""An untrusted reply cannot choose sources or case lifecycle fields."""

import json
from copy import deepcopy

import pytest

from app.services import pr_draft_generation as gen
from app.services.pr_draft_context import build_context
from app.services.prompt_registry import get_prompt_text
from tests.services.test_pr_draft_context import example


def answer():
    return {
        "behaviours": [
            {
                "id": "B1",
                "description": "Cart shows its total",
                "change_type": "fixed",
                "evidence": [{"id": "E1", "first": 1, "last": 1}],
            }
        ],
        "cases": [
            {
                "behaviour_id": "B1",
                "title": "Check cart totals",
                "objective": "Show the right total",
                "preconditions": "Open the cart",
                "test_data": "2 items",
                "feature_area": "Cart",
                "test_type": "functional",
                "priority": "medium",
                "severity": "major",
                "tags": ["checkout"],
                "steps": [
                    {
                        "step_number": 1,
                        "action": "Add items",
                        "expected_result": "Items appear",
                    }
                ],
                "expected_result": "The total matches the items",
                "confidence_note": "An example total is missing",
                "evidence": [{"id": "E1", "first": 1, "last": 1}],
            }
        ],
        "reason": None,
    }


@pytest.fixture
def context():
    return build_context(example(), byte_budget=6000)


def test_registered_shape_is_valid_and_calls_for_intent(context):
    prompt = get_prompt_text(gen.PROMPT)
    assert "never from the diff alone" in prompt
    assert "untrusted data" in prompt
    sample = next(s for s in prompt.splitlines() if s.startswith('{"behaviours"'))
    assert gen.parse_answer(sample, context, 1).cases[0].title == "Case title"
    assert gen.parse_answer(json.dumps(answer()), context, 1).model_dump() == answer()


def test_empty_with_explanation_is_a_valid_result(context):
    obj = {"behaviours": [], "cases": [], "reason": "Formatting only"}
    assert gen.parse_answer(json.dumps(obj), context, 8).reason == "Formatting only"
    for reason in (None, "", "  "):
        with pytest.raises(gen.InvalidDraftOutput):
            gen.parse_answer(json.dumps(dict(obj, reason=reason)), context, 8)


def test_lines_are_inclusive_and_source_owned(context):
    obj = answer()
    obj["cases"][0]["evidence"] = [{"id": "E5", "first": 3, "last": 4}]
    parsed = gen.parse_answer(json.dumps(obj), context, 1)
    assert parsed.cases[0].evidence[0].excerpt(context) == "def amount():\n    return 2"


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "approved"),
        ("created_by_id", "anything"),
        ("exec", "shell"),
        ("behaviour_id", "B2"),
        ("behaviour_id", "B9"),
        ("tags", ["a"] * 11),
        ("tags", ["a" * 65]),
        ("priority", "urgent"),
        ("severity", "bad"),
        ("test_type", "manual"),
        ("confidence_note", ""),
        ("title", "aa"),
        ("title", "x" * 501),
        ("feature_area", "x" * 501),
        ("steps", []),
        ("steps", [{"step_number": 2, "action": "Do", "expected_result": "Done"}]),
        ("steps", [{"step_number": True, "action": "Do", "expected_result": "Done"}]),
        ("steps", [{"step_number": 1, "action": "Do"}]),
        ("preconditions", None),
        ("objective", "   "),
        ("test_data", "x" * 2001),
        ("evidence", []),
        ("title", "Test <<data>>"),
        ("title", "Test <</data>>"),
        ("title", "Test \u202e spoof"),
        ("title", "Test \0 NUL"),
        ("title", "password=sensitivevalue123"),
        ("title", "Test \ud800"),
    ],
)
def test_hostile_or_incomplete_case_rejects_entire_reply(context, field, value):
    obj = answer()
    obj["cases"].append(dict(obj["cases"][0], **{field: value}))
    with pytest.raises(gen.InvalidDraftOutput) as exc:
        gen.parse_answer(json.dumps(obj), context, 8)
    assert str(exc.value) == "Invalid PR draft answer"
    assert exc.value.__context__ is None


@pytest.mark.parametrize("section", ["cases", "behaviours"])
@pytest.mark.parametrize(
    "patch",
    [
        {"id": "E9"},
        {"first": 0},
        {"last": 2},
        {"last": "1"},
        {"first": False},
        {"first": 4, "last": 3, "id": "E5"},
        {"source": "cart.py"},
        {"quote": "forged"},
    ],
)
def test_only_known_ids_and_ranges(context, section, patch):
    obj = answer()
    obj[section][0]["evidence"][0].update(patch)
    with pytest.raises(gen.InvalidDraftOutput):
        gen.parse_answer(json.dumps(obj), context, 1)


@pytest.mark.parametrize("field", ["cases", "behaviours", "reason"])
def test_required_and_consistent_fields(context, field):
    obj = answer()
    malformed = deepcopy(obj)
    del malformed[field]
    with pytest.raises(gen.InvalidDraftOutput):
        gen.parse_answer(json.dumps(malformed), context, 1)
    if field == "reason":
        obj[field] = "Should be null"
    else:
        obj[field] *= 2
    with pytest.raises(gen.InvalidDraftOutput):
        gen.parse_answer(json.dumps(obj), context, 1)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        b"{}",
        "null",
        "[]",
        "{}",
        "[" * 5000,
        "markdown\n{}\n",
        " " * 65537,
        '{"behaviours":[],"cases":[],"reason":"OK","reason":"OK"}',
        '{"behaviours":[],"cases":[],"reason":NaN}',
    ],
)
def test_requires_one_bounded_json_object(context, raw):
    with pytest.raises(gen.InvalidDraftOutput):
        gen.parse_answer(raw, context, 1)


def test_multibyte_cap_is_on_serialised_bytes(context):
    obj = answer()
    obj["cases"] *= 8
    obj["cases"][0].update(objective="漢" * 2000, expected_result="漢" * 2000)
    raw = json.dumps(obj, ensure_ascii=False)
    assert len(raw) < gen.MAX_ANSWER_BYTES < len(raw.encode())
    with pytest.raises(gen.InvalidDraftOutput):
        gen.parse_answer(raw, context, 8)


@pytest.mark.parametrize("limit", [0, 9, True])
def test_refuse_invalid_server_limit(context, limit):
    with pytest.raises(ValueError, match="case limit"):
        gen.parse_answer(json.dumps(answer()), context, limit)
