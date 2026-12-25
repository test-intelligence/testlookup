"""Prompt registry + enforced manifest gate.

Pins the whole contract:
  * byte-identity — every prompt moved into the registry hashes to the SAME
    sha256[:12] as the original inline constant it replaced (hashes frozen
    below at move time, 2026-07-15);
  * registry ⇄ manifest sync (``check_manifest``) and manifest ⇄ attestation
    sync (``check_attestation``) are green on this tree;
  * drift is detected — a hash mismatch, a version mismatch, a stale manifest
    entry, and a manifest change without a fresh attestation all fail;
  * the quality-gate mirror (``scripts/quality_gate.py`` guard
    ``ai.prompt-manifest-sync``) agrees with the registry implementation;
  * call sites render byte-identically through the registry (template
    ``.format`` equivalence for the two runtime-composed prompts).
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

from app.services import prompt_registry as pr  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

# ── Frozen byte-identity pins ────────────────────────────────────────────────
# sha256(text)[:12] of the ORIGINAL inline constants, captured before the move
# (AI-F2, 2026-07-15). If one of these fails, the "zero behavior change" claim
# of the registry migration is broken — do not update these without
# understanding why.
_ORIGINAL_HASHES = {
    "summary_renderer_system": "42fc12956d2f",
    "summary_renderer_developer": "58d153d90e99",
    "run_compare_system": "bbba41240c3f",
    "run_compare_report": "5272dd391090",
    "release_risk_reasoning": "a152fb254091",
    "regression_watchman_classify": "2ac1510063fd",
    "defect_promotion_ticket": "45d88cc4d33b",
    "fast_classifier_system": "9d46ffbbed7b",
    "finetune_reasoning_system": "3ea37c087b6b",
    "test_case_review": "43f1dfbc6c86",
    "test_case_coverage": "16988c2ae516",
    "test_case_strategy": "2070533050ae",
    "test_case_plan_optimizer": "97d09e4d78eb",
}
# MCP template texts, reconstructed as {placeholder} templates from the
# original f-strings — same bytes once rendered (placeholders were plain
# ``{name}`` interpolations with no format specs).
_ORIGINAL_MCP_HASHES = {
    "mcp.weekly_quality_digest": "b96eda2d909a",
    "mcp.flakiness_investigation": "479ef097d997",
    "mcp.suite_health_check": "b6bfbd9fe1cd",
}
# The ORIGINAL hashes of the two templates the API/MCP launch QA changed
# (2026-11-23). ``investigate_failure`` v1 gave ``get_test_case`` an argument it
# does not have and looked a run up by searching for a test case id (TL-QA-09);
# ``defect_triage_session`` v1 listed OPEN defects only (TL-QA-16).
_MCP_LAUNCH_QA_V1_HASHES = {
    "mcp.investigate_failure": "590cb27ee41f",
    "mcp.defect_triage_session": "670026c0afac",
}
# The ORIGINAL summary layer hashes — v2 deliberately differs (F-3): each layer
# now returns ``evidence_ids`` so citations resolve against a server-built
# catalogue instead of being recovered by verbatim text matching on one layer.
_SUMMARY_LAYER_V1_HASHES = {
    "summary_incident_view": "470a2488b718",
    "summary_evidence_pack": "54b0e91c81d9",
    "summary_action_plan": "ecf7e2106438",
}

# The ORIGINAL react_triage (v1) hash — v2 deliberately differs (AI-F3 recall).
_REACT_TRIAGE_V1_HASH = "e8d6ac6b354e"

# The ORIGINAL summary_system (v1) hash, captured before the move like the
# others — v2 deliberately differs (W23c F-1, owner-approved 2026-11-03).
_SUMMARY_SYSTEM_V1_HASH = "3b2f2b5fde10"

# The ORIGINAL summary_executive (v1) hash, from the byte-identity pins above —
# v2 deliberately differs (F-OR07-2, owner-approved 2026-11-05).
_SUMMARY_EXECUTIVE_V1_HASH = "9885ab3d7268"


# ── Byte identity ────────────────────────────────────────────────────────────


def test_moved_prompts_are_byte_identical_to_originals():
    for pid, original_hash in _ORIGINAL_HASHES.items():
        p = pr.get_prompt(pid)
        assert p.content_hash == original_hash, (
            f"{pid} no longer matches the pre-move constant "
            f"({p.content_hash} != {original_hash})"
        )
        assert p.version == 1, f"{pid} bumped without updating this pin"


def test_summary_layers_are_deliberate_v2():
    """F-3: the three claim-bearing layers gained an evidence_ids contract.

    Pinned like every other deliberate bump — the change is visible as a diff
    here, and v1's structural anchors are asserted to have survived so the edit
    cannot quietly rewrite the layer's shape while adding citations.
    """
    anchors = {
        "summary_incident_view": '"criticality": "CRITICAL | HIGH | MEDIUM | LOW"',
        "summary_evidence_pack": '"top_stack_traces"',
        "summary_action_plan": '"immediate_mitigation"',
    }
    # summary_incident_view is v3: D-145 dropped "release_impact" (see below).
    versions = {"summary_incident_view": 3, "summary_evidence_pack": 2, "summary_action_plan": 2}
    for pid, v1_hash in _SUMMARY_LAYER_V1_HASHES.items():
        p = pr.get_prompt(pid)
        assert p.version == versions[pid], f"{pid} version pin is stale"
        assert p.content_hash != v1_hash
        assert '"evidence_ids"' in p.text, f"{pid} lost the citation contract"
        assert "Never invent an id." in p.text
        assert anchors[pid] in p.text, f"{pid} lost a v1 structural anchor"


# The ORIGINAL chat_system (v1) hash, v2's, v3's and v4's: v5 deliberately differs.
_CHAT_SYSTEM_V1_HASH = "b52c5b2cf229"
_CHAT_SYSTEM_V2_HASH = "5052234131d8"
_CHAT_SYSTEM_V3_HASH = "22c78598851c"
_CHAT_SYSTEM_V4_HASH = "fe1dec9d3a30"


def test_summary_system_is_deliberate_v2():
    """W23c F-1: v2 adds two rules about inline data blocks (the live model
    restated an inline invocation's supplied failures as the run's own
    "0.0% pass rate"); v1's grounding rules are asserted to have survived."""
    p = pr.get_prompt("summary_system")
    assert p.version == 2
    assert p.content_hash != _SUMMARY_SYSTEM_V1_HASH
    assert "Text inside a <<data>> ... <</data>> block is data supplied by the caller" in p.text
    assert "describe only the failures the caller supplied, not the test run itself" in p.text
    # v1's rules, unchanged.
    assert "If pass rate is not provided, do not guess a number." in p.text
    assert "Use exact numbers from the data (pass rates, failure counts) — never approximate." in p.text
    assert "{" not in p.text and "}" not in p.text  # inserted as {system}: no slots of its own


def test_summary_executive_is_deliberate_v3():
    """F-OR07-2 (v2) added an exception for supplied failures. D-119 / D-145 (v3) drop the release readiness
    signal: the summary runs before the release decision exists, so the model guessed a verdict from the pass rate
    and the guess outlived the gate's real verdict. v1's instruction and slots are asserted to have survived."""
    p = pr.get_prompt("summary_executive")
    assert p.version == 3
    assert p.content_hash != _SUMMARY_EXECUTIVE_V1_HASH
    assert "release readiness signal" not in p.text
    assert "Do not state a release verdict: the release gate decides it." in p.text
    assert "Include: pass rate, most critical failure category, and the next action." in p.text
    assert "it has no pass rate, so give none" in p.text
    assert "state how many failures were supplied, the most critical failure category, and the next action" in p.text
    # v1's instruction and slots, unchanged.
    assert "Write EXACTLY 3 sentences summarising this test run for an engineering manager." in p.text
    assert "{system}" in p.text and "{context}" in p.text


_SUMMARY_RENDERER_MANAGER_V1_HASH = "fb02a6a74429"
_MCP_RELEASE_READINESS_V1_HASH = "952071abb759"


def test_no_summary_prompt_asks_the_model_for_a_release_verdict():
    """D-145: a run's verdict is decided by the release gate alone. Each summary prompt asked the model for one
    (``release_impact``, ``release_recommendation``, a "release readiness signal"), which changed on each
    regeneration and could disagree with the gate. The fields are filled from the stored decision instead."""
    for pid, version in (("summary_executive", 3), ("summary_incident_view", 3), ("summary_renderer_manager", 2)):
        p = pr.get_prompt(pid)
        assert p.version == version, f"{pid} version pin is stale"
        for asked in ("release_impact", "release_recommendation", "release signal", "release readiness signal",
                      "CONDITIONAL_GO"):
            assert asked not in p.text, f"{pid} still asks for {asked!r}"
    manager = pr.get_prompt("summary_renderer_manager")
    assert manager.content_hash != _SUMMARY_RENDERER_MANAGER_V1_HASH
    assert '"scope_of_impact"' in manager.text and '"key_risks"' in manager.text  # v1's shape survived


def test_mcp_release_readiness_report_reads_the_gate_verdict():
    """D-120: the template called project readiness "the primary signal" and offered a Conditional Go that the
    release level never emits. v2 points at the stored gate verdict. v3 (TL-QA-10) reads the NAMED release's
    stored gate first, without recording one, and lists ACTIVE defects (TL-QA-16)."""
    mcp = pr._load_mcp_templates()
    if not mcp:
        pytest.skip("mcp/prompts/templates.py not present in this checkout")
    entry = mcp["mcp.release_readiness_report"]
    assert entry["version"] == 3
    assert entry["content_hash"] != _MCP_RELEASE_READINESS_V1_HASH
    import ast

    source = (REPO_ROOT / "mcp" / "prompts" / "templates.py").read_text(encoding="utf-8")
    templates = next(
        ast.literal_eval(node.value)
        for node in ast.parse(source).body
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "PROMPT_TEMPLATES"
    )
    text = templates["mcp.release_readiness_report"]
    assert "primary signal" not in text
    assert "CONDITIONAL GO" not in text
    assert "🟢 GO / 🔴 NO-GO / ⚪ NOT EVALUATED" in text
    assert "{project_id}" in text and "{release_version}" in text
    assert '1. Call `get_release_gate` with release="{release_version}", project="{project_id}", evaluate=False.' in text
    assert "evaluate=True" not in text
    assert 'resolution_status="ACTIVE"' in text


def test_mcp_templates_changed_by_the_launch_qa_are_versioned():
    """TL-QA-09 / TL-QA-16: the two recipes were corrected, so each moved to v2 with a new hash."""
    mcp = pr._load_mcp_templates()
    if not mcp:
        pytest.skip("mcp/prompts/templates.py not present in this checkout")
    for pid, v1_hash in _MCP_LAUNCH_QA_V1_HASHES.items():
        assert mcp[pid]["version"] == 2, pid
        assert mcp[pid]["content_hash"] != v1_hash, pid


def test_chat_system_is_deliberate_v5():
    """v3 (2026-10-09) is the prompt of a tool-calling chat agent: v2's
    single-shot path had no per-test history and invented one. v4
    (2026-10-10) adds one rule: earlier answers' lookups are not replayed, so
    their facts are not to be retracted without contrary data (measured: a
    real 2026-08-25 analysis cited in turn 1 was "corrected" away in turn 2).
    v5 (D-0010, GPT-6) adds one rule: the runs and tests an answer names are shown as links under it (asked for
    links, the model said it could not give any and told the reader to search Runs, above the very links)."""
    p = pr.get_prompt("chat_system")
    assert p.version == 5
    assert p.content_hash not in (
        _CHAT_SYSTEM_V1_HASH, _CHAT_SYSTEM_V2_HASH, _CHAT_SYSTEM_V3_HASH, _CHAT_SYSTEM_V4_HASH,
    )
    assert "do not retract or \"correct\" one unless the snapshot or a tool result now contradicts it" in p.text
    assert "is shown as a link under your answer (up to eight)" in p.text
    assert "never say you cannot provide links" in p.text
    assert "never tell the reader to search for a build or test you named" in p.text
    # The slots the agent fills.
    for slot in ("{now}", "{project_scope}", "{snapshot}"):
        assert slot in p.text
    assert "{intent_label}" not in p.text  # the regex intent router is gone
    # The grounding rules the measured fabrications broke.
    assert "Never estimate or invent a count, rate, streak, date" in p.text
    assert "The snapshot has no history for any test" in p.text
    assert "get_test_history" in p.text and "check_quarantine_status" in p.text
    assert "do not call a regression flaky" in p.text
    p.text.format(now="n", project_scope="p", snapshot="s")  # no stray braces


def test_chat_copilot_react_prompt_is_retired():
    """The ReAct loop it drove never ran (create_react_agent rejected
    BudgetedLLM on every message); the agent uses native tool calling."""
    assert "chat_copilot_react" not in pr.registry_prompt_ids()


def test_react_triage_is_deliberate_v3():
    """v3 moves citation identifiers server-side: the model must return an
    EMPTY ``evidence_references`` array, and citations are derived from the
    tool observations that actually executed. That is an anti-fabrication
    guarantee, so pin it — a prompt that invites the model to author its own
    reference_ids has regressed the contract."""
    p = pr.get_prompt("react_triage")
    assert p.version == 3
    assert p.content_hash != _REACT_TRIAGE_V1_HASH
    # v3's reason for existing
    assert '"evidence_references": []' in p.text
    assert "MUST be an empty array" in p.text
    assert "never" in p.text and "invent citation identifiers" in p.text
    # v2's memory-recall rule survived the edit
    assert "recall_similar_failures" in p.text
    assert "six investigation tools" in p.text
    # v1's structural anchors survived the edit
    assert "Final Answer: {{valid JSON object as specified above}}" in p.text
    assert "{agent_scratchpad}" in p.text


def test_mcp_templates_are_byte_identical_to_originals():
    mcp = pr._load_mcp_templates()
    if not mcp:
        pytest.skip("mcp/prompts/templates.py not present in this checkout")
    for pid, original_hash in _ORIGINAL_MCP_HASHES.items():
        assert mcp[pid]["content_hash"] == original_hash, pid
        assert mcp[pid]["version"] == 1


# ── Registry ⇄ manifest ⇄ attestation sync (the enforced gate, unit level) ──


def test_manifest_in_sync_with_registry():
    assert pr.check_manifest() == []


def test_attestation_matches_current_manifest_and_passes():
    assert pr.check_attestation() == []
    attestation = pr.load_attestation()
    assert attestation["verdict"] == "pass"
    assert attestation["manifest_digest"] == pr.manifest_digest(
        pr.load_manifest()["prompts"]
    )
    assert {gate["status"] for gate in attestation["gate_results"]} <= {
        verdict.value for verdict in pr.EvalVerdict
    }


def test_manifest_pins_every_registered_prompt():
    manifest = pr.load_manifest()
    pinned = set(manifest["prompts"])
    assert set(pr.registry_prompt_ids()) <= pinned
    for pid in pr.registry_prompt_ids():
        assert manifest["prompts"][pid]["content_hash"] == pr.get_prompt(pid).content_hash


def _write_manifest_copy(tmp_path: Path, mutate) -> Path:
    manifest = pr.load_manifest()
    mutate(manifest)
    path = tmp_path / "prompt_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_hash_drift_is_detected(tmp_path):
    path = _write_manifest_copy(
        tmp_path,
        lambda m: m["prompts"]["react_triage"].__setitem__("content_hash", "deadbeef0000"),
    )
    problems = pr.check_manifest(manifest_path=path)
    assert any("react_triage" in p and "drifted" in p for p in problems)


def test_version_drift_is_detected(tmp_path):
    path = _write_manifest_copy(
        tmp_path,
        lambda m: m["prompts"]["chat_system"].__setitem__("version", 99),
    )
    problems = pr.check_manifest(manifest_path=path)
    assert any("chat_system" in p and "version" in p for p in problems)


def test_stale_manifest_entry_is_detected(tmp_path):
    path = _write_manifest_copy(
        tmp_path,
        lambda m: m["prompts"].__setitem__(
            "ghost_prompt", {"version": 1, "content_hash": "abcabcabcabc"},
        ),
    )
    problems = pr.check_manifest(manifest_path=path)
    assert any("ghost_prompt" in p and "stale" in p for p in problems)


def test_manifest_change_without_attestation_fails(tmp_path):
    # A legitimate-looking manifest edit (correct hash for a hypothetical
    # next version) still fails the attestation check because the digest moved.
    def bump(m):
        m["prompts"]["chat_system"]["version"] += 1

    path = _write_manifest_copy(tmp_path, bump)
    problems = pr.check_attestation(manifest_path=path)
    assert any("without a fresh eval-gate attestation" in p for p in problems)


def test_missing_attestation_fails(tmp_path):
    problems = pr.check_attestation(attestation_path=tmp_path / "missing.json")
    assert problems and "--attest" in problems[0]


def test_failed_verdict_fails(tmp_path):
    attestation = pr.load_attestation()
    attestation["verdict"] = "fail"
    path = tmp_path / "prompt_manifest_eval.json"
    path.write_text(json.dumps(attestation), encoding="utf-8")
    problems = pr.check_attestation(attestation_path=path)
    assert any("not pass" in p for p in problems)


# ── Attestation CLI behavior ────────────────────────────────────────────────


def test_offline_attest_writes_a_complete_passing_attestation(tmp_path, monkeypatch):
    attestation_path = tmp_path / "prompt_manifest_eval.json"
    manifest = {"prompts": {"prompt-a": {"version": 1, "content_hash": "abc123"}}}
    versions = {"prompt-a": "v1:abc123"}
    gate_results = [{"task_type": "classification", "status": "PASS"}]
    messages: list[str] = []

    monkeypatch.setattr(pr, "ATTESTATION_PATH", attestation_path)
    monkeypatch.setattr(pr, "check_manifest", lambda: [])
    monkeypatch.setattr(pr, "load_manifest", lambda: manifest)
    monkeypatch.setattr(pr, "registry_versions", lambda: versions)
    monkeypatch.setattr(pr, "_offline_gate_results", lambda: ("pass", gate_results))
    monkeypatch.setattr(pr, "_echo", messages.append)

    assert pr._attest("change-42", offline=True, notes="coverage slice") == 0

    payload = json.loads(attestation_path.read_text(encoding="utf-8"))
    assert payload["change_id"] == "change-42"
    assert payload["verdict"] == "pass"
    assert payload["mode"] == "offline_golden"
    assert payload["eval_gate_run_id"] is None
    assert payload["gate_results"] == gate_results
    assert payload["prompt_versions"] == versions
    assert payload["manifest_digest"] == pr.manifest_digest(manifest["prompts"])
    assert payload["notes"] == "coverage slice"
    checksum = payload["eval_manifest_checksum"]
    assert len(checksum) == 64
    assert (tmp_path / "eval_manifests" / f"{checksum}.json").is_file()
    assert messages and "verdict=pass" in messages[-1]


def test_offline_gate_never_passes_without_candidate_recordings():
    verdict, _ = pr._offline_gate_results()
    assert verdict is pr.EvalVerdict.INSUFFICIENT_SAMPLES


def test_attest_refuses_manifest_drift_without_overwriting_file(tmp_path, monkeypatch):
    attestation_path = tmp_path / "prompt_manifest_eval.json"
    attestation_path.write_text("existing-attestation\n", encoding="utf-8")
    messages: list[str] = []

    monkeypatch.setattr(pr, "ATTESTATION_PATH", attestation_path)
    monkeypatch.setattr(pr, "check_manifest", lambda: ["prompt-a hash drifted"])
    monkeypatch.setattr(pr, "_echo", messages.append)

    assert pr._attest("change-43", offline=True, notes="") == 1
    assert attestation_path.read_text(encoding="utf-8") == "existing-attestation\n"
    assert any("out of sync" in message for message in messages)
    assert any("prompt-a hash drifted" in message for message in messages)


def test_online_attest_failure_does_not_replace_existing_attestation(tmp_path, monkeypatch):
    attestation_path = tmp_path / "prompt_manifest_eval.json"
    attestation_path.write_text("existing-attestation\n", encoding="utf-8")
    messages: list[str] = []

    async def fail_gate(_change_id: str):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(pr, "ATTESTATION_PATH", attestation_path)
    monkeypatch.setattr(pr, "check_manifest", lambda: [])
    monkeypatch.setattr(pr, "_online_gate_result", fail_gate)
    monkeypatch.setattr(pr, "_echo", messages.append)

    assert pr._attest("change-44", offline=False, notes="") == 1
    assert attestation_path.read_text(encoding="utf-8") == "existing-attestation\n"
    assert any("retry with --offline" in message for message in messages)


# ── Quality-gate mirror (scripts/quality_gate.py) ────────────────────────────


def _load_quality_gate_module():
    path = REPO_ROOT / "scripts" / "quality_gate.py"
    if not path.exists():
        pytest.skip("scripts/quality_gate.py not present")
    spec = importlib.util.spec_from_file_location("quality_gate_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_quality_gate_guard_green_on_this_tree():
    qg = _load_quality_gate_module()
    assert qg._ai_prompt_manifest_sync() == []


def test_quality_gate_guard_detects_drift_and_missing_attestation(tmp_path):
    qg = _load_quality_gate_module()
    tampered = _write_manifest_copy(
        tmp_path,
        lambda m: m["prompts"]["react_triage"].__setitem__("content_hash", "deadbeef0000"),
    )
    violations = qg._ai_prompt_manifest_sync(manifest_path=tampered)
    messages = [v.message for v in violations]
    assert any("react_triage" in m and "drifted" in m for m in messages)
    # Attestation digest no longer matches the tampered manifest either.
    assert any("attestation" in m for m in messages)

    violations = qg._ai_prompt_manifest_sync(
        attestation_path=tmp_path / "missing_attestation.json",
    )
    assert any("attestation missing" in v.message for v in violations)


def test_quality_gate_digest_mirrors_registry():
    qg = _load_quality_gate_module()
    prompts = pr.load_manifest()["prompts"]
    assert qg._prompt_manifest_digest(prompts) == pr.manifest_digest(prompts)
    assert qg._prompt_content_hash("abc") == pr.content_hash("abc")


def test_quality_gate_guard_is_registered():
    qg = _load_quality_gate_module()
    assert "ai.prompt-manifest-sync" in qg.GUARD_BY_NAME


def test_attestation_pins_model_routing_and_reviewer_sources():
    expected = {
        "backend/app/services/llm_factory.py",
        "backend/app/services/model_router.py",
        "backend/app/services/agent_capability_registry.py",
        "backend/app/agents/reviewer_agent.py",
    }
    assert set(pr.EVAL_ATTESTATION_WATCHED_PATHS) == expected
    assert pr.load_attestation()["watched_sources"] == pr.attestation_watched_sources()


def test_attestation_source_hash_is_independent_of_checkout_line_endings(tmp_path):
    relative = pr.EVAL_ATTESTATION_WATCHED_PATHS[0]
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(b"first\nsecond\n")
    lf_hash = pr.attestation_watched_sources(tmp_path)[relative]
    target.write_bytes(b"first\r\nsecond\r\n")

    assert pr.attestation_watched_sources(tmp_path)[relative] == lf_hash


# ── Public API shape ─────────────────────────────────────────────────────────


def test_get_prompt_unknown_id_raises_with_known_ids():
    with pytest.raises(KeyError) as exc:
        pr.get_prompt("nope_not_a_prompt")
    assert "react_triage" in str(exc.value)


def test_version_tags_have_stable_shape():
    tag_re = re.compile(r"^v\d+:[0-9a-f]{12}$")
    versions = pr.registry_versions()
    assert len(versions) >= 24
    for pid, tag in versions.items():
        assert tag_re.match(tag), (pid, tag)
    used = pr.prompt_versions_used("react_triage", "fast_classifier_system")
    assert set(used) == {"react_triage", "fast_classifier_system"}
    assert used["react_triage"] == pr.get_prompt("react_triage").version_tag


def test_registry_digest_is_stable_sha256():
    d1, d2 = pr.registry_digest(), pr.registry_digest()
    assert d1 == d2
    assert re.fullmatch(r"[0-9a-f]{64}", d1)


# ── Call-site equivalence ────────────────────────────────────────────────────


def test_call_sites_import_registry_texts():
    from app.services import agent as agent_mod
    from app.services import summary_renderer as sr
    from app.services.training import classifier as tc

    assert agent_mod.SYSTEM_PROMPT == pr.get_prompt_text("react_triage")
    assert sr._SYSTEM_PROMPT == pr.get_prompt_text("summary_renderer_system")
    assert sr._DEVELOPER_PROMPT == pr.get_prompt_text("summary_renderer_developer")
    assert sr._MANAGER_PROMPT == pr.get_prompt_text("summary_renderer_manager")
    assert tc._CLASSIFIER_SYSTEM == pr.get_prompt_text("fast_classifier_system")


def test_anomaly_narrative_template_renders_like_old_fstring():
    pass_rate, total_tests = 87.456, 123
    descriptions = "- [HIGH] db down\n- [LOW] slow test"
    expected = (
        f"Summarise these test anomalies in 2-3 sentences for an engineering team.\n"
        f"Pass rate: {pass_rate:.1f}%  |  Total tests: {total_tests}\n"
        f"Findings:\n{descriptions}\n\n"
        f"Mention the most critical finding first and suggest a concrete next action."
    )
    got = pr.get_prompt_text("anomaly_narrative").format(
        pass_rate=pass_rate, total_tests=total_tests, descriptions=descriptions,
    )
    assert got == expected


def test_chat_compression_template_renders_like_old_fstring():
    transcript = "USER: why does {weird} test fail\nASSISTANT: because"
    expected = (
        "Summarise the following QA analysis chat conversation in 4-6 bullet points. "
        "Preserve: specific test names, build numbers, pass rates, failure categories, "
        "key findings, and any decisions or actions discussed. Be concise.\n\n"
        f"{transcript}"
    )
    got = pr.get_prompt_text("chat_compression").format(transcript=transcript)
    assert got == expected


def test_summary_prompt_versions_map_uses_registry_tags():
    pytest.importorskip("langgraph")
    from app.agents import summary_agent as sa

    assert sa._SUMMARY_PROMPT_VERSIONS["system"] == pr.get_prompt("summary_system").version_tag
    assert sa._SYSTEM_PROMPT == pr.get_prompt_text("summary_system")
    assert sa._ACTION_PLAN_PROMPT == pr.get_prompt_text("summary_action_plan")


def test_case_generation_preserves_draft_contract_and_links_requirements():
    prompt = pr.get_prompt("test_case_generate")
    assert prompt.version == 2
    assert prompt.content_hash != "fb6a09db0b78"  # v1
    assert prompt.content_hash == "73cbd145ff95"
    for field in ("test_cases", "steps", "verification", "requirement_refs"):
        assert field in prompt.text
    requirements = pr.get_prompt("test_case_requirements")
    assert requirements.version == 2
    assert requirements.content_hash != "bb7ac3d6884b"  # v1
    assert requirements.content_hash == "ee09fef522b5"
    for field in ("ears", "source", "ambiguity", "blocking_ambiguity", "open_questions"):
        assert field in requirements.text
