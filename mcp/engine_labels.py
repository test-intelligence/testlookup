"""The names of the analysis engines, as the web app shows them (issue 998).

The API stores an engine as a short key (``rules``, ``llm``, ``slm``). The web
app never prints the key: it shows "Rules-Based", "LLM (AI Agent)", "Small
model". Text written for a person here uses the same names; structured output
(``--json`` / ``-o yaml``, and the structured fields of an MCP result) keeps the
stored key, because scripts read it.

``ENGINE_NAMES`` and ``ENGINE_ALIASES`` mirror ``ENGINE_NAME`` and
``ENGINE_ALIAS`` in ``frontend/src/content/labels.ts``; a test reads that file
as text and holds the two together. This is the one mapping of this package.
"""
from __future__ import annotations

from typing import Any, Final, Mapping, Optional

#: = ``ENGINE_NAME`` in ``frontend/src/content/labels.ts``.
ENGINE_NAMES: Final[Mapping[str, str]] = {
    "auto": "Auto",
    "llm": "LLM (AI Agent)",
    "ml": "Machine Learning",
    "rules": "Rules-Based",
    "slm": "Small model",
    "deterministic": "Rules only",
    "mixed": "Mixed engines",
    "hybrid": "Hybrid",
    "react_agent": "Full investigation",
    "fast_classifier": "Fast-path classifier",
    "tiered_root_cause": "Tiered root cause",
    "investigator": "Investigator",
    "hint": "Project hint",
    "human_corrected": "Human review",
    "agent_memory": "Agent memory",
    "embedding": "Similarity match",
    "keyword": "Keyword match",
    "manual": "Set by a person",
    "blocked": "Blocked",
    "unknown": "Unknown engine",
}
#: = ``ENGINE_ALIAS`` there: other spellings the server has used for one engine.
ENGINE_ALIASES: Final[Mapping[str, str]] = {
    "rule": "rules",
    "rules_engine": "rules",
    "heuristic": "rules",
    "ml_classifier": "ml",
    "classifier": "ml",
    "local_llm": "llm",
    "react": "react_agent",
    "fast_path": "fast_classifier",
}
#: What a sentence says where a side recorded no engine (``ai_history_core._engine_word``).
NO_ENGINE: Final = "no engine"


def engine_key(value: Any) -> str:
    """The stored key with its aliases folded (``Heuristic`` -> ``rules``); ``""`` when nothing was recorded."""
    if not isinstance(value, str):
        return ""
    key = "_".join(value.strip().lower().replace("-", " ").split())
    return ENGINE_ALIASES.get(key, key)


def engine_name(value: Any) -> Optional[str]:
    """``rules`` -> ``Rules-Based``; ``None`` for a value no map names.

    ``None`` and not the value: what the server sent is not trusted text, so the
    caller prints it through its own cleaning, as it did before.
    """
    return ENGINE_NAMES.get(engine_key(value))


def engine_words_in(sentence: str, frm: Any, to: Any) -> str:
    """A sentence an older server stored around two engine keys, with each engine's name.

    ``... between these versions (rules -> llm).`` and ``Baseline analysed by
    rules; current by llm.`` are the two the server writes (``labels.ts``
    ``engineWordsIn``). Any other sentence is returned as it came.
    """
    stored = [value.strip() if isinstance(value, str) and value.strip() else "none" for value in (frm, to)]
    names = [NO_ENGINE if value == "none" else engine_name(value) for value in stored]
    if None in names:
        return sentence
    a, b = stored
    return (
        sentence
        .replace(f"({a} -> {b})", f"({names[0]} -> {names[1]})")
        .replace(f"analysed by {a}; current by {b}.", f"analysed by {names[0]}; current by {names[1]}.")
    )
