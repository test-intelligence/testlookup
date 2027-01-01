"""Issue 1075: a sentence the server stores uses the web app's labels, from one map.

``app/core/display_labels.py`` mirrors three frontend maps: the engines
(``ENGINE_NAME`` in ``frontend/src/content/labels.ts``), the verdicts
(``DECISION_LABEL`` in ``frontend/src/components/ui/statusVocabulary.ts``) and the
failure categories (``FAILURE_CATEGORY_LABEL``). A run comparison's stored summary
said "Baseline analysed by rules; current by llm." and "Verdict GO -> NO_GO" beside
a banner reading "Rules-Based", "LLM (AI Agent)", "Go" and "No-Go"; these tests
hold the server's words to the screen's. The frontend files are read as TEXT (no
Node in the backend suite), like the other frontend-parity pins.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core import display_labels as labels
from app.services import ai_history_core as core
from app.services.ai_history_read_service import deterministic_sentence
from app.services.classification_hint_service import CATEGORY_LABELS

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"
LABELS_TS = FRONTEND / "content" / "labels.ts"
STATUS_TS = FRONTEND / "components" / "ui" / "statusVocabulary.ts"


def _read(path: Path) -> str:
    if not path.exists():
        pytest.fail(f"{path} is missing: the parity this test pins has nothing to read")
    return path.read_text(encoding="utf-8")


def _block(source: str, name: str) -> str:
    match = re.search(rf"(?:export )?const {name}\b[^=]*=\s*\{{(.*?)\n\}}", source, re.S)
    assert match, f"{name} is not declared as an object literal"
    return match.group(1)


def _info_labels(source: str, name: str) -> dict[str, str]:
    """``auto: { label: 'Auto', hint: … }`` -> ``{'auto': 'Auto'}``."""
    return dict(re.findall(r"(\w+):\s*\{\s*label:\s*'([^']*)'", _block(source, name)))


def _frontend_engine_names() -> dict[str, str]:
    source = _read(LABELS_TS)
    info = {"ANALYSIS_ENGINE_INFO": _info_labels(source, "ANALYSIS_ENGINE_INFO"),
            "MODEL_TIER_INFO": _info_labels(source, "MODEL_TIER_INFO")}
    names: dict[str, str] = {}
    for key, literal, ref_map, ref_key in re.findall(
        r"^\s*(\w+):\s*(?:'([^']*)'|(\w+)\.(\w+)\.label),?\s*$", _block(source, "ENGINE_NAME"), re.M
    ):
        names[key] = literal if not ref_map else info[ref_map][ref_key]
    return names


def _string_record(source: str, name: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+):\s*'([^']*)'", _block(source, name)))


def test_the_parser_reads_the_frontend_maps():
    """Positive control: an empty read would make every parity test below pass on nothing."""
    assert len(_frontend_engine_names()) >= 20
    assert _frontend_engine_names()["rules"] == "Rules-Based"
    assert _string_record(_read(STATUS_TS), "DECISION_LABEL")["no_go"] == "No-Go"
    assert _string_record(_read(LABELS_TS), "FAILURE_CATEGORY_LABEL")["product_bug"] == "Product bug"


def test_engine_names_are_the_web_apps():
    assert dict(labels.ENGINE_LABELS) == _frontend_engine_names()
    aliases = dict(re.findall(r"(\w+):\s*'(\w+)'", _block(_read(LABELS_TS), "ENGINE_ALIAS")))
    assert dict(labels.ENGINE_ALIASES) == aliases and aliases


def test_verdict_words_are_the_web_apps():
    assert dict(labels.VERDICT_LABELS) == _string_record(_read(STATUS_TS), "DECISION_LABEL")


def test_failure_category_words_are_the_web_apps():
    assert dict(labels.FAILURE_CATEGORY_LABELS) == _string_record(_read(LABELS_TS), "FAILURE_CATEGORY_LABEL")
    # The classification-hint service reads the same map (it had its own copy).
    assert CATEGORY_LABELS == {
        "PRODUCT_BUG": "Product bug", "INFRASTRUCTURE": "Infrastructure", "TEST_DATA": "Test data",
        "AUTOMATION_DEFECT": "Automation defect", "FLAKY": "Flaky",
    }


@pytest.mark.parametrize(
    ("stored", "label"),
    [("rules", "Rules-Based"), ("llm", "LLM (AI Agent)"), ("ml", "Machine Learning"), ("heuristic", "Rules-Based"),
     ("LLM", "LLM (AI Agent)"), ("mixed", "Mixed engines"), ("brand_new_engine", "Brand new engine"),
     (None, "no engine"), ("", "no engine")],
)
def test_engine_label(stored, label):
    assert labels.engine_label(stored) == label


@pytest.mark.parametrize(
    ("stored", "label"),
    [("GO", "Go"), ("NO_GO", "No-Go"), ("CONDITIONAL_GO", "Conditional"), ("no-go", "No-Go"),
     ("PENDING_REVIEW", "Pending review"), (None, "none")],
)
def test_verdict_label(stored, label):
    assert labels.verdict_label(stored) == label


@pytest.mark.parametrize(
    ("stored", "label"),
    [("PRODUCT_BUG", "Product bug"), ("INFRASTRUCTURE", "Infrastructure"), ("AUTOMATION_DEFECT", "Automation defect"),
     ("TEST_DATA", "Test data"), ("FLAKY", "Flaky"), ("NEW_KIND", "New kind"), (None, "none")],
)
def test_failure_category_label(stored, label):
    assert labels.failure_category_label(stored) == label


STORED_VALUE = re.compile(r"\b(?:rules|llm|ml|NO_GO|CONDITIONAL_GO|GO|PRODUCT_BUG|INFRASTRUCTURE|AUTOMATION_DEFECT|TEST_DATA)\b")


def _diff() -> dict:
    return {
        "has_changes": True,
        "provenance": core._diff_provenance(
            {"engine": "rules", "mode_counts": {"rules": 2}}, {"engine": "llm", "mode_counts": {"llm": 2}}, "cross_run"
        ),
        "verdict": {"changed": True, "from": "GO", "to": "NO_GO", "from_risk": 35, "to_risk": 72},
        "tests": {"changed": [{
            "material": True, "test_name": "checkout total includes tax",
            "category": {"from": "INFRASTRUCTURE", "to": "PRODUCT_BUG"},
            "previous_confidence": 60, "current_confidence": 85,
        }]},
    }


def test_a_new_comparison_summary_is_written_in_the_labels():
    """The three sentences a comparison stores: none carries a stored engine, verdict or category."""
    diff = _diff()
    lines = core.build_ai_changes(diff)
    assert lines == [
        "Baseline analysed by Rules-Based; current by LLM (AI Agent). "
        "Category changes may reflect the engine, not the product.",
        "Verdict Go -> No-Go (risk 35 -> 72)",
        "checkout total includes tax: Infrastructure -> Product bug (confidence 60 -> 85)",
    ]
    sentence = deterministic_sentence(diff)
    assert sentence.startswith("Compared with the baseline run: verdict Go -> No-Go")
    for text in [*lines, sentence]:
        assert not STORED_VALUE.search(text), text
        assert text.isascii(), text  # the lines stay plain ASCII (contract W03 3.3)


def test_the_versions_note_and_the_unchanged_verdict_use_the_labels():
    note = core._diff_provenance({"engine": "ml"}, {"engine": None}, "versions")["note"]
    assert note == "The analysis engine changed between these versions (Machine Learning -> no engine)."
    same = deterministic_sentence({"has_changes": True, "verdict": {"changed": False, "to": "CONDITIONAL_GO"}})
    assert same == "Compared with the baseline run: verdict Conditional (unchanged)."


def test_a_models_own_name_is_kept():
    """Only the engine is a stored value; a model change names the models as they are."""
    prov = core._diff_provenance(
        {"engine": "llm", "llm_provider": "ollama", "llm_model": "llama3.1"},
        {"engine": "llm", "llm_provider": "ollama", "llm_model": "rules"}, "versions",
    )
    assert prov["note"] == "The analysis model changed between these versions (llama3.1 -> rules)."
