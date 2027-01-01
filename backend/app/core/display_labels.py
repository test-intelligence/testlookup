"""Display labels for stored values in sentences the server writes (issue 1075).

The web app never prints a stored value (``rules``, ``NO_GO``, ``PRODUCT_BUG``): it
asks ``frontend/src/content/labels.ts`` for the words. A sentence the SERVER writes
and stores (a run comparison's deterministic summary and its "analysis changes"
lines) has to use the same words, or the stored text says "rules" beside a banner
that says "Rules-Based".

This module is the server's one source for those words. The maps mirror the
frontend's (``ENGINE_NAME``, ``DECISION_LABEL``, ``FAILURE_CATEGORY_LABEL``);
``tests/test_display_labels_frontend_parity.py`` holds the two together.

Pure: imports nothing from ``app``. Every function falls back to readable words
for a key no map names and never raises.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

# ── Analysis engines (``analysis_mode`` / a digest's ``engine``) ──────────────

#: = ``ENGINE_NAME`` in ``frontend/src/content/labels.ts``.
ENGINE_LABELS: Final[Mapping[str, str]] = {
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
#: What a sentence says where a side recorded no engine at all.
NO_ENGINE: Final = "no engine"

# ── Verdicts (``ReleaseDecision``) ────────────────────────────────────────────

#: = ``DECISION_LABEL`` in ``frontend/src/components/ui/statusVocabulary.ts``.
VERDICT_LABELS: Final[Mapping[str, str]] = {
    "go": "Go",
    "conditional": "Conditional",
    "no_go": "No-Go",
}
_VERDICT_ALIASES: Final[Mapping[str, str]] = {
    "conditional_go": "conditional",
    "nogo": "no_go",
}

# ── Failure categories (``FailureCategory``) ──────────────────────────────────

#: = ``FAILURE_CATEGORY_LABEL`` in ``frontend/src/content/labels.ts``.
FAILURE_CATEGORY_LABELS: Final[Mapping[str, str]] = {
    "product_bug": "Product bug",
    "automation_defect": "Automation defect",
    "test_data": "Test data",
    "infrastructure": "Infrastructure",
    "flaky": "Flaky",
    "unknown": "Unknown",
    "other": "Other",
}


def _key(value: Any) -> str:
    return "_".join(str(value if value is not None else "").strip().lower().replace("-", " ").split())


def plain_label(value: Any) -> str:
    """``recheck_scheduled`` -> ``Recheck scheduled``: the fallback for a value no map names."""
    words = " ".join(str(value if value is not None else "").replace("_", " ").replace(".", " ").replace("-", " ").split())
    return (words[:1].upper() + words[1:].lower()) if words else ""


def engine_label(value: Any, *, empty: str = NO_ENGINE) -> str:
    """``rules`` -> ``Rules-Based``, ``llm`` -> ``LLM (AI Agent)``; ``empty`` when none was recorded."""
    key = _key(value)
    if not key or key == "none":
        return empty
    key = ENGINE_ALIASES.get(key, key)
    return ENGINE_LABELS.get(key) or plain_label(value)


def verdict_label(value: Any, *, empty: str = "none") -> str:
    """``NO_GO`` -> ``No-Go``, ``CONDITIONAL_GO`` -> ``Conditional``; ``empty`` when there is none."""
    key = _key(value)
    if not key:
        return empty
    key = _VERDICT_ALIASES.get(key, key)
    return VERDICT_LABELS.get(key) or plain_label(value)


def failure_category_label(value: Any, *, empty: str = "none") -> str:
    """``PRODUCT_BUG`` -> ``Product bug``; ``empty`` when the analysis recorded no category."""
    key = _key(value)
    if not key:
        return empty
    return FAILURE_CATEGORY_LABELS.get(key) or plain_label(value)
