"""An assistant can follow every result to the next call, and is told which engine answered.

Found by running real assistants against a real stack: the run list printed the
first eight characters of a run's id, every run tool refused them, and a Codex
session stopped there. The stubs in the other tests used ids they already knew.
"""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import server  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
RUN = "22222222-2222-4222-8222-222222222222"
TEST = "33333333-3333-4333-8333-333333333333"
OTHER = "44444444-4444-4444-8444-444444444444"
FINGERPRINT = "d0d98499" * 8


@pytest.fixture
def ask(monkeypatch):
    """Call a registered tool with the real MCP HTTP client and one canned REST answer."""
    monkeypatch.setattr(client, "_request_access_token", lambda: "qa-caller")

    def call(tool, arguments, body):
        async def run():
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
            async with httpx.AsyncClient(transport=transport, base_url="http://backend") as http:
                monkeypatch.setattr(client, "_client", http)
                result = await server.mcp.call_tool(tool, arguments)
                text = "\n".join(block.text for block in result.content if block.type == "text")
                assert not result.is_error, text
                return text

        return asyncio.run(run())

    return call


def test_the_run_list_prints_the_id_the_run_tools_take(ask):
    row = {"id": RUN, "build_number": "build-7", "status": "FAILED", "pass_rate": 50.0, "total_tests": 2}
    text = ask("list_test_runs", {"project_id": PROJECT}, {"items": [row], "total": 1, "pages": 1})
    assert f"`{RUN}`" in text


def test_a_failure_cluster_shows_the_id_preview_defect_takes(ask):
    row = {"cluster_id": "cl_001", "label": "Gateway timeout", "size": 7, "representative_error": "refused", "member_test_ids": []}
    assert "`cl_001`" in ask("get_failure_clusters", {"run_id": RUN}, [row])


@pytest.mark.parametrize("kind, entity_id, link, expected", [
    ("test_run", RUN, f"/runs/{RUN}", [f"run_id: `{RUN}`"]),
    ("test_case", TEST, f"/runs/{RUN}/tests/{TEST}", [f"test_id: `{TEST}`", f"run_id: `{RUN}`"]),
    ("release", OTHER, f"/releases/{OTHER}", [f"release_id: `{OTHER}`"]),
    ("flaky_test", f"{PROJECT}:{FINGERPRINT}", "/flaky", [f"fingerprint: `{FINGERPRINT}`"]),
])
def test_a_global_search_hit_carries_the_ids_for_the_next_call(ask, kind, entity_id, link, expected):
    hit = {"entity_type": kind, "entity_id": entity_id, "title": "x", "subtitle": "y", "project_id": PROJECT, "navigation_url": link}
    text = ask("global_search", {"query": "x"}, {"items": [hit], "total": 1})
    for part in [*expected, f"project_id: `{PROJECT}`"]:
        assert part in text


def test_a_suite_hit_shows_no_made_up_id(ask):
    hit = {"entity_type": "suite", "entity_id": f"{PROJECT}:Checkout", "title": "Checkout", "subtitle": "", "navigation_url": "/x"}
    text = ask("global_search", {"query": "x"}, {"items": [hit], "total": 1})
    assert "Checkout" in text and " · " not in text and f"{PROJECT}:Checkout" not in text


def test_a_test_case_search_hit_carries_its_test_and_run_ids(ask):
    hit = {"test_case_id": TEST, "test_run_id": RUN, "test_name": "pays", "suite_name": "Checkout", "status": "FAILED"}
    text = ask("search_test_cases", {"query": "pays"}, {"items": [hit], "total": 1})
    assert f"test_id: `{TEST}`" in text and f"run_id: `{RUN}`" in text


def _analysis(provenance):
    return {"test_case_id": TEST, "failure_category": "FLAKY", "confidence_score": 85, "root_cause_summary": "often fails",
            "llm_provider": "ollama", "llm_model": "qwen2.5:7b-instruct", "provenance": provenance}


def test_a_rules_result_is_not_credited_to_the_model_that_never_answered(ask):
    text = ask("trigger_ai_analysis", {"test_case_id": TEST}, _analysis(
        {"mode_used": "rules", "fallback_from": "llm", "fallback_reason": "llm_error: ConnectError"}))
    assert "**LLM:**" not in text
    assert "**Engine:** Rules-Based" in text and "did not produce this result" in text
    assert "**Fallback:** LLM (AI Agent) was asked for" in text and "ConnectError" in text


@pytest.mark.parametrize("provenance", [{"mode_used": "llm"}, None], ids=["llm-answered", "no-record"])
def test_a_model_result_still_names_the_model(ask, provenance):
    text = ask("trigger_ai_analysis", {"test_case_id": TEST}, _analysis(provenance))
    assert "**LLM:** ollama / " in text and "qwen2.5:7b-instruct" in text
    assert "**Engine:**" not in text and "Fallback" not in text


#: ``row['id'][:8]`` or ``str(row.get('run_id') or '')[:8]``: an id from a REST answer, cut before it is printed.
CUT_ID = re.compile(r"""(\[['"](\w*_)?id['"]\]|\.get\(['"](\w*_)?id['"][^)]*\))[^\[\n`]{0,12}\[:\d+\]""")


def test_no_tool_cuts_an_id_it_read_from_the_api():
    assert CUT_ID.search("`{r['id'][:8]}`") and CUT_ID.search("str(t.get('test_case_id', '?'))[:16]"), "the pattern matches nothing"
    files = sorted((MCP_DIR / "tools").glob("*.py"))
    assert len(files) > 10
    cut = [f"{path.name}:{number}" for path in files
           for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if CUT_ID.search(line)]
    assert not cut, f"an id is cut here, and no tool accepts a cut id: {cut}"
