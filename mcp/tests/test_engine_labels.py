"""Issue 998: text for a person names an analysis engine as the web app does, from one map.

``engine_labels.py`` mirrors ``ENGINE_NAME`` and ``ENGINE_ALIAS`` of
``frontend/src/content/labels.ts``. The frontend file is read as TEXT here, so a
label renamed on screen fails this test until the map follows. What the commands
and tools print with it is pinned in their own tests; structured output keeps the
stored key.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import engine_labels as labels  # type: ignore[import]

LABELS_TS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "content" / "labels.ts"


def _source() -> str:
    if not LABELS_TS.exists():
        pytest.fail(f"{LABELS_TS} is missing: the parity this test pins has nothing to read")
    return LABELS_TS.read_text(encoding="utf-8")


def _block(name: str) -> str:
    match = re.search(rf"(?:export )?const {name}\b[^=]*=\s*\{{(.*?)\n\}}", _source(), re.S)
    assert match, f"{name} is not declared as an object literal"
    return match.group(1)


def _info_labels(name: str) -> dict[str, str]:
    """``auto: { label: 'Auto', hint: ... }`` -> ``{'auto': 'Auto'}``."""
    return dict(re.findall(r"(\w+):\s*\{\s*label:\s*'([^']*)'", _block(name)))


def _frontend_engine_names() -> dict[str, str]:
    info = {name: _info_labels(name) for name in ("ANALYSIS_ENGINE_INFO", "MODEL_TIER_INFO")}
    names: dict[str, str] = {}
    entries = [line for line in _block("ENGINE_NAME").splitlines() if line.strip() and not line.strip().startswith("//")]
    for line in entries:
        match = re.fullmatch(r"\s*(\w+):\s*(?:'([^']*)'|(\w+)\.(\w+)\.label),?\s*", line)
        assert match, f"ENGINE_NAME has an entry this test cannot read: {line!r}"
        key, literal, ref_map, ref_key = match.groups()
        names[key] = literal if ref_map is None else info[ref_map][ref_key]
    return names


def test_the_parser_reads_the_frontend_map():
    """Positive control: an empty read would let the parity test pass on nothing."""
    names = _frontend_engine_names()
    assert len(names) >= 20
    assert (names["rules"], names["llm"], names["ml"], names["slm"]) == (
        "Rules-Based", "LLM (AI Agent)", "Machine Learning", "Small model",
    )


def test_the_engine_names_are_the_web_apps():
    assert dict(labels.ENGINE_NAMES) == _frontend_engine_names()


def test_the_aliases_are_the_web_apps():
    aliases = dict(re.findall(r"(\w+):\s*'(\w+)'", _block("ENGINE_ALIAS")))
    assert aliases and dict(labels.ENGINE_ALIASES) == aliases
    assert set(aliases.values()) <= set(labels.ENGINE_NAMES), "an alias leads to a named engine"


@pytest.mark.parametrize(("stored", "shown"), [
    ("rules", "Rules-Based"), ("llm", "LLM (AI Agent)"), ("ml", "Machine Learning"), ("slm", "Small model"),
    ("deterministic", "Rules only"), ("mixed", "Mixed engines"), ("human_corrected", "Human review"),
    ("LLM", "LLM (AI Agent)"), (" Rules ", "Rules-Based"), ("heuristic", "Rules-Based"), ("fast-path", "Fast-path classifier"),
])
def test_a_stored_engine_reads_as_its_name(stored, shown):
    assert labels.engine_name(stored) == shown


@pytest.mark.parametrize("value", [None, "", "  ", "quantum", "rules; rm -rf", 7, {"rules": 1}, ["llm"]])
def test_a_value_no_map_names_is_left_to_the_caller(value):
    """Not trusted text: the caller prints it through its own cleaning."""
    assert labels.engine_name(value) is None


def test_a_note_an_older_server_stored_reads_with_the_names():
    versions = "The analysis engine changed between these versions (rules -> llm)."
    assert labels.engine_words_in(versions, "rules", "llm") == (
        "The analysis engine changed between these versions (Rules-Based -> LLM (AI Agent))."
    )
    runs = "Baseline analysed by rules; current by llm. Category changes may reflect the engine, not the product."
    assert labels.engine_words_in(runs, "rules", "llm").startswith(
        "Baseline analysed by Rules-Based; current by LLM (AI Agent). Category"
    )
    assert labels.engine_words_in("Baseline analysed by none; current by ml.", None, "ml") == (
        "Baseline analysed by no engine; current by Machine Learning."
    )


def test_a_sentence_that_already_has_the_names_or_another_shape_is_kept():
    new = "Baseline analysed by Rules-Based; current by LLM (AI Agent)."
    assert labels.engine_words_in(new, "rules", "llm") == new
    other = "The rules changed: llm was added."
    assert labels.engine_words_in(other, "rules", "llm") == other
    assert labels.engine_words_in("(quantum -> llm)", "quantum", "llm") == "(quantum -> llm)"
