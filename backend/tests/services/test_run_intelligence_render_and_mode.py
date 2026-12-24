"""The developer / manager / executive views of a run summary.

``get_run_mode_summary`` is what ``GET /runs/{id}/intelligence/summary?mode=``
and the intelligence export hand a reader. Before this file the unit suite
never executed it, nor the deterministic ``_render_*_markdown`` documents it
falls back to when no LLM variant is available -- the prose a developer or a
manager is actually given when the model is offline.

What is pinned here:

* the three renderers: every section, the em-dash placeholders for missing
  fields, no empty headings, and the audience split (stack traces and log
  anomalies are developer-only; release impact and rollback guidance are
  manager-only);
* the mode switch: an unknown mode is served as ``executive``; a cached
  variant is used without regenerating; a failed on-demand variant falls back
  to the deterministic document; the evidence pack is only returned to the
  developer view;
* the on-demand variant builder, when PostgreSQL cannot be read: it falls back
  to the stored Mongo layers for the cause, stack traces and release hint, and
  caches the variant it rendered;
* the PostgreSQL fallback when Mongo has no document, and the error when the
  run does not exist either.

The LLM seam (``summary_renderer.render_*_summary``) is replaced with a
deterministic stand-in; Mongo is a small in-memory fake.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateTable

from app.db.mongo import Collections
from app.models.postgres import AIAnalysis, FailureCluster, Project, ReleaseDecision

# Aliased: pytest would try to collect a class named `Test*`.
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import summary_assembler, summary_renderer
from app.services.run_intelligence_service import (
    _render_developer_markdown,
    _render_executive_markdown,
    _render_manager_markdown,
    get_run_mode_summary,
)

RUN_ID = uuid.UUID("2f7c0b1e-9a51-4c47-9a1e-0d3f6b8e4c21")

LAYER1 = "3 of 120 tests failed in checkout; payments regressed."
LAYER2 = {
    "likely_cause": "Tax service returns 503 under load",
    "scope": "checkout-e2e (3 tests)",
    "criticality": "HIGH",
    "release_impact": "Blocks release 2026.12",
}
LAYER3 = {
    "top_stack_traces": [
        'Traceback (most recent call last):\n  File "pay.py", line 9\nAssertionError: 40 != 44',
        "TimeoutError: element #pay not visible",
    ],
    "log_anomalies": ["503 from tax-svc x14", "p99 latency 8.2s"],
    "data_sources_used": ["junit", "server_logs"],
    "similar_historical_failures": ["test_pay_total", "", None, "test_tax_rounding"],
}
LAYER4 = {
    "fix_recommendations": [
        "Add a retry around the tax client",
        "Raise tax-svc replicas",
    ],
    "validation_steps": ["Re-run checkout-e2e", "Check tax-svc p99 < 1s"],
    "immediate_mitigation": "Pin tax-svc to 2026.11.3",
    "rollback_guidance": "Roll back payments-api to build 141",
    "owner_hints": {"release_manager": "NO_GO — tax regression blocks checkout"},
}


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


# ── Fakes ────────────────────────────────────────────────────────────────────


class _Collection:
    def __init__(self, doc: dict | None, *, fail_update: bool = False) -> None:
        self.doc = doc
        self.find_calls: list[dict] = []
        self.updates: list[tuple[dict, dict]] = []
        self.fail_update = fail_update

    async def find_one(self, query: dict) -> dict | None:
        self.find_calls.append(query)
        # Mongo hands back a fresh document each time; the service pops `_id`.
        return dict(self.doc) if self.doc is not None else None

    async def update_one(self, query: dict, update: dict) -> None:
        if self.fail_update:
            raise RuntimeError("mongo write refused")
        self.updates.append((query, update))


class _Mongo:
    def __init__(self, collection: _Collection) -> None:
        self.collection = collection

    def __getitem__(self, name: str) -> _Collection:
        assert name == Collections.RUN_SUMMARIES
        return self.collection


def _doc(**overrides: Any) -> dict:
    doc: dict[str, Any] = {
        "_id": "mongo-object-id",
        "test_run_id": str(RUN_ID),
        "layer1_executive_summary": LAYER1,
        "layer2_incident_view": LAYER2,
        "layer3_evidence_pack": LAYER3,
        "layer4_action_plan": LAYER4,
        "citations": [{"source": "junit", "ref": "pay.py:9"}],
        "provenance": {"model": "qwen2.5:7b"},
        "generated_at": "2026-12-16T10:00:00+00:00",
        "fallback_used": False,
    }
    doc.update(overrides)
    return doc


def _unreadable_db() -> Any:
    """A session whose every query fails: the variant builder must survive it."""
    return SimpleNamespace(execute=AsyncMock(side_effect=RuntimeError("db down")))


@pytest.fixture
def renderers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Deterministic stand-ins for the LLM renderers; record what they were given."""
    seen: dict[str, Any] = {"calls": [], "assembled_inputs": []}
    real_assemble = summary_assembler.assemble_context

    def spy_assemble(**kwargs: Any) -> dict:
        seen["assembled_inputs"].append(kwargs)
        return real_assemble(**kwargs)

    async def developer(assembled: dict) -> dict:
        seen["calls"].append("developer")
        return {
            "headline": "Tax client times out",
            "root_cause_analysis": "503s from tax-svc",
            "fix_recommendations": ["retry tax client"],
            "citations": [{"source": "stack_trace"}],
            "fallback_used": True,
        }

    async def manager(assembled: dict) -> dict:
        seen["calls"].append("manager")
        return {
            "executive_summary": "Checkout is blocked by a tax regression",
            "release_recommendation": "NO_GO",
            "key_risks": ["checkout totals wrong"],
        }

    monkeypatch.setattr(summary_assembler, "assemble_context", spy_assemble)
    monkeypatch.setattr(summary_renderer, "render_developer_summary", developer)
    monkeypatch.setattr(summary_renderer, "render_manager_summary", manager)
    return seen


# ── _render_developer_markdown ───────────────────────────────────────────────


class TestDeveloperMarkdown:
    def test_every_section_renders_in_reading_order(self):
        md = _render_developer_markdown(LAYER1, LAYER2, LAYER3, LAYER4)
        headings = [line for line in md.splitlines() if line.startswith("## ")]
        assert headings == [
            "## Summary",
            "## What Failed",
            "## Evidence Pack",
            "## Fix Recommendations",
            "## Validation Steps",
        ]
        assert f"## Summary\n{LAYER1}" in md
        assert "**Likely cause:** Tax service returns 503 under load" in md
        assert "**Scope:** checkout-e2e (3 tests)" in md
        assert "**Criticality:** HIGH" in md

    def test_the_evidence_pack_carries_traces_anomalies_and_sources(self):
        md = _render_developer_markdown(None, None, LAYER3, None)
        assert "**Data sources:** junit, server_logs" in md
        # Each stack trace is fenced on its own, so a multi-line trace stays readable.
        assert md.count("```") == 4
        assert "```\nTimeoutError: element #pay not visible\n```" in md
        assert "**Log anomalies:**\n- 503 from tax-svc x14\n- p99 latency 8.2s" in md

    def test_fix_and_validation_steps_are_bulleted(self):
        md = _render_developer_markdown(None, None, None, LAYER4)
        assert (
            "## Fix Recommendations\n- Add a retry around the tax client\n- Raise tax-svc replicas"
            in md
        )
        assert (
            "## Validation Steps\n- Re-run checkout-e2e\n- Check tax-svc p99 < 1s" in md
        )

    def test_missing_fields_print_a_dash_not_none(self):
        md = _render_developer_markdown(
            None, {"criticality": "LOW"}, {"top_stack_traces": None}, {"x": 1}
        )
        assert "None" not in md
        assert (
            "**Likely cause:** —" in md
            and "**Scope:** —" in md
            and "**Criticality:** LOW" in md
        )
        assert "**Data sources:** —" in md
        # No traces or anomalies: their sub-headings are left out, not printed empty.
        assert "Stack traces" not in md and "Log anomalies" not in md
        assert "## Fix Recommendations\n—" in md and "## Validation Steps\n—" in md

    @pytest.mark.parametrize("empty", [None, {}, ""])
    def test_no_layers_renders_an_empty_document(self, empty):
        assert _render_developer_markdown(empty, empty, empty, empty) == ""

    def test_only_present_layers_get_a_heading(self):
        md = _render_developer_markdown(LAYER1, None, None, None)
        assert md == f"## Summary\n{LAYER1}"

    def test_sections_are_separated_by_one_blank_line(self):
        md = _render_developer_markdown(LAYER1, LAYER2, None, None)
        assert f"{LAYER1}\n\n## What Failed" in md
        assert "\n\n\n" not in md


# ── _render_manager_markdown ─────────────────────────────────────────────────


class TestManagerMarkdown:
    def test_every_section_renders_in_reading_order(self):
        md = _render_manager_markdown(LAYER1, LAYER2, LAYER4)
        headings = [line for line in md.splitlines() if line.startswith("## ")]
        assert headings == [
            "## Executive Summary",
            "## Impact",
            "## Recommended Actions",
        ]
        assert "**Criticality:** HIGH" in md
        assert "**Release impact:** Blocks release 2026.12" in md
        assert "**Scope:** checkout-e2e (3 tests)" in md
        assert "**Immediate:** Pin tax-svc to 2026.11.3" in md
        assert "**Rollback guidance:** Roll back payments-api to build 141" in md

    def test_the_manager_view_omits_the_developer_only_technical_detail(self):
        md = _render_manager_markdown(LAYER1, LAYER2, LAYER4)
        for technical in (
            "Traceback",
            "AssertionError",
            "503 from tax-svc",
            "Data sources",
            "Add a retry around the tax client",
            "Re-run checkout-e2e",
            "Likely cause",
        ):
            assert technical not in md, technical

    def test_the_developer_view_omits_the_manager_only_release_detail(self):
        md = _render_developer_markdown(LAYER1, LAYER2, LAYER3, LAYER4)
        for managerial in (
            "Release impact",
            "Blocks release 2026.12",
            "Rollback guidance",
            "Roll back payments-api",
            "Pin tax-svc",
        ):
            assert managerial not in md, managerial

    @pytest.mark.parametrize("release_impact", [None, ""])
    def test_an_empty_release_impact_prints_a_dash(self, release_impact):
        md = _render_manager_markdown(None, {"release_impact": release_impact}, None)
        assert "**Release impact:** —" in md
        assert "**Criticality:** —" in md and "**Scope:** —" in md
        assert "None" not in md

    def test_absent_mitigation_and_rollback_leave_only_the_heading(self):
        md = _render_manager_markdown(None, None, {"fix_recommendations": ["dev-only"]})
        assert md == "## Recommended Actions"
        assert "Immediate" not in md and "Rollback" not in md

    def test_rollback_alone_is_shown_without_an_immediate_line(self):
        md = _render_manager_markdown(
            None, None, {"rollback_guidance": "Roll back to 141"}
        )
        assert md == "## Recommended Actions\n**Rollback guidance:** Roll back to 141"

    def test_no_layers_renders_an_empty_document(self):
        assert _render_manager_markdown(None, None, None) == ""


class TestExecutiveMarkdown:
    def test_summary_and_one_status_line(self):
        md = _render_executive_markdown(LAYER1, LAYER2)
        assert md == (
            f"## Summary\n{LAYER1}\n\n"
            "**Criticality:** HIGH | **Release impact:** Blocks release 2026.12"
        )

    def test_missing_fields_print_a_dash(self):
        assert _render_executive_markdown(None, {"release_impact": None}) == (
            "**Criticality:** — | **Release impact:** —"
        )

    def test_nothing_renders_nothing(self):
        assert _render_executive_markdown(None, None) == ""


# ── get_run_mode_summary: a stored Mongo summary ─────────────────────────────


class TestModeSummaryFromStoredLayers:
    async def test_an_unknown_mode_is_served_as_the_executive_view(self, renderers):
        mongo = _Mongo(_Collection(_doc()))
        out = await get_run_mode_summary(RUN_ID, "ceo", _unreadable_db(), mongo)
        assert out["mode"] == "executive"
        assert out["markdown_report"] == _render_executive_markdown(LAYER1, LAYER2)
        assert renderers["calls"] == []  # executive never asks the model
        assert mongo.collection.find_calls == [{"test_run_id": str(RUN_ID)}]

    async def test_the_executive_view_returns_the_stored_layers_but_not_the_evidence(
        self, renderers
    ):
        out = await get_run_mode_summary(
            RUN_ID, "executive", _unreadable_db(), _Mongo(_Collection(_doc()))
        )
        assert out["test_run_id"] == str(RUN_ID)
        assert out["executive_summary"] == LAYER1 == out["layer1_executive"]
        assert out["layer2_incident"] == LAYER2 and out["layer4_action_plan"] == LAYER4
        assert out["layer3_evidence"] is None
        assert out["citations"] == [{"source": "junit", "ref": "pay.py:9"}]
        assert out["provenance"] == {"model": "qwen2.5:7b"}
        assert out["generated_at"] == "2026-12-16T10:00:00+00:00"
        assert out["fallback_used"] is False
        # Blank similar-failure entries are dropped.
        assert out["similar_failures"] == [
            {"test_name": "test_pay_total"},
            {"test_name": "test_tax_rounding"},
        ]
        assert "mongo-object-id" not in str(
            out
        )  # Mongo's `_id` never leaks into the payload

    async def test_a_legacy_executive_summary_key_is_still_read(self, renderers):
        doc = _doc(layer1_executive_summary=None, executive_summary="Legacy one-liner")
        out = await get_run_mode_summary(
            RUN_ID, "executive", _unreadable_db(), _Mongo(_Collection(doc))
        )
        assert out["executive_summary"] == "Legacy one-liner"
        assert out["markdown_report"].startswith("## Summary\nLegacy one-liner")

    async def test_a_cached_developer_variant_is_served_without_regenerating(
        self, renderers
    ):
        cached = {
            "headline": "Cached: tax client times out",
            "root_cause_analysis": "503s",
            "fix_recommendations": ["retry"],
            "citations": [{"source": "cached"}],
            "fallback_used": True,
        }
        collection = _Collection(_doc(mode_variants={"developer": cached}))
        out = await get_run_mode_summary(
            RUN_ID, "developer", _unreadable_db(), _Mongo(collection)
        )

        assert renderers["calls"] == [] and collection.updates == []
        assert out["mode"] == "developer"
        assert out["executive_summary"] == "Cached: tax client times out"
        assert out["markdown_report"].startswith(
            "## Summary\nCached: tax client times out\n\n## Root Cause\n503s"
        )
        assert out["citations"] == [
            {"source": "cached"}
        ]  # the variant's, not the document's
        assert out["fallback_used"] is True
        assert out["layer3_evidence"] == LAYER3
        assert out["similar_failures"] == [
            {"test_name": "test_pay_total"},
            {"test_name": "test_tax_rounding"},
        ]

    async def test_a_variant_without_a_headline_falls_back_to_the_stored_summary(
        self, renderers
    ):
        collection = _Collection(_doc(mode_variants={"manager": {"key_risks": ["x"]}}))
        out = await get_run_mode_summary(
            RUN_ID, "manager", _unreadable_db(), _Mongo(collection)
        )
        assert out["executive_summary"] == LAYER1
        assert out["fallback_used"] is False
        assert out["citations"] == []

    async def test_a_missing_manager_variant_is_rendered_and_cached(self, renderers):
        collection = _Collection(_doc())
        out = await get_run_mode_summary(
            RUN_ID, "manager", _unreadable_db(), _Mongo(collection)
        )

        assert renderers["calls"] == ["manager"]
        assert collection.updates == [
            (
                {"test_run_id": str(RUN_ID)},
                {
                    "$set": {
                        "mode_variants.manager": {
                            "executive_summary": "Checkout is blocked by a tax regression",
                            "release_recommendation": "NO_GO",
                            "key_risks": ["checkout totals wrong"],
                        }
                    }
                },
            )
        ]
        assert out["executive_summary"] == "Checkout is blocked by a tax regression"
        assert "## Release Recommendation\nNO_GO" in out["markdown_report"]

    async def test_a_failed_developer_variant_falls_back_to_the_deterministic_document(
        self,
        renderers,
        monkeypatch,
    ):
        monkeypatch.setattr(
            summary_renderer,
            "render_developer_summary",
            AsyncMock(side_effect=RuntimeError("ollama unreachable")),
        )
        collection = _Collection(_doc())
        out = await get_run_mode_summary(
            RUN_ID, "developer", _unreadable_db(), _Mongo(collection)
        )

        assert collection.updates == []  # nothing rendered, nothing cached
        assert out["markdown_report"] == _render_developer_markdown(
            LAYER1, LAYER2, LAYER3, LAYER4
        )
        assert out["executive_summary"] == LAYER1
        assert (
            out["layer3_evidence"] == LAYER3
        )  # the developer view keeps the evidence pack
        assert out["citations"] == [{"source": "junit", "ref": "pay.py:9"}]

    async def test_a_failed_manager_variant_falls_back_without_the_evidence_pack(
        self, renderers, monkeypatch
    ):
        monkeypatch.setattr(
            summary_renderer,
            "render_manager_summary",
            AsyncMock(side_effect=RuntimeError("ollama unreachable")),
        )
        out = await get_run_mode_summary(
            RUN_ID, "manager", _unreadable_db(), _Mongo(_Collection(_doc()))
        )
        assert out["markdown_report"] == _render_manager_markdown(
            LAYER1, LAYER2, LAYER4
        )
        assert out["layer3_evidence"] is None
        assert "Traceback" not in out["markdown_report"]

    async def test_a_cache_write_failure_still_serves_the_rendered_variant(
        self, renderers
    ):
        collection = _Collection(_doc(), fail_update=True)
        out = await get_run_mode_summary(
            RUN_ID, "developer", _unreadable_db(), _Mongo(collection)
        )
        assert out["executive_summary"] == "Tax client times out"
        assert out["fallback_used"] is True


class TestOnDemandVariantWithoutPostgres:
    """When PostgreSQL cannot be read, the builder uses the stored Mongo layers."""

    async def test_the_stored_cause_traces_and_release_hint_feed_the_variant(
        self, renderers
    ):
        await get_run_mode_summary(
            RUN_ID, "developer", _unreadable_db(), _Mongo(_Collection(_doc()))
        )
        (inputs,) = renderers["assembled_inputs"]

        assert (
            inputs["run_data"]["branch"] == "unknown"
        )  # no real run data was readable
        analyses = inputs["analyses"]
        assert (
            analyses["_doc_cause"]["root_cause_summary"]
            == "Tax service returns 503 under load"
        )
        assert analyses["_doc_cause"]["failure_category"] == "HIGH"
        traces = [k for k in analyses if k.startswith("_trace_")]
        assert traces == ["_trace_0", "_trace_1"]
        assert analyses["_trace_1"]["evidence_references"] == [
            {
                "source": "stack_trace",
                "excerpt": "TimeoutError: element #pay not visible",
            },
        ]
        # "NO_GO — tax regression blocks checkout" -> the verdict before the dash.
        assert inputs["release_decision"] == {"recommendation": "NO_GO"}
        assert inputs["clusters"] is None
        assert inputs["similar_failures"] == [
            {"test_name": "test_pay_total"},
            {"test_name": "test_tax_rounding"},
        ]

    async def test_at_most_three_stack_traces_are_used(self, renderers):
        layer3 = {**LAYER3, "top_stack_traces": [f"trace {i}" for i in range(6)]}
        await get_run_mode_summary(
            RUN_ID,
            "developer",
            _unreadable_db(),
            _Mongo(_Collection(_doc(layer3_evidence_pack=layer3))),
        )
        (inputs,) = renderers["assembled_inputs"]
        assert sorted(k for k in inputs["analyses"] if k.startswith("_trace_")) == [
            "_trace_0",
            "_trace_1",
            "_trace_2",
        ]

    async def test_no_layers_and_no_database_still_renders(self, renderers):
        doc = _doc(
            layer2_incident_view=None,
            layer3_evidence_pack=None,
            layer4_action_plan=None,
        )
        out = await get_run_mode_summary(
            RUN_ID, "developer", _unreadable_db(), _Mongo(_Collection(doc))
        )
        (inputs,) = renderers["assembled_inputs"]
        assert inputs["analyses"] == {} and inputs["release_decision"] is None
        assert out["similar_failures"] == []
        assert out["executive_summary"] == "Tax client times out"


class TestOnDemandVariantFromPostgres:
    """With a readable database the variant is built from the run's real rows."""

    @pytest.fixture
    async def db(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            # Tables only: several indexes on these models are Postgres-only.
            for model in (
                Project,
                RunRow,
                CaseRow,
                AIAnalysis,
                ReleaseDecision,
                FailureCluster,
            ):
                await conn.execute(CreateTable(model.__table__))
        async with AsyncSession(engine, expire_on_commit=False) as session:
            pid = uuid.uuid4()
            session.add(
                Project(
                    id=pid,
                    name="Checkout",
                    slug=f"checkout-{pid.hex[:8]}",
                    is_active=True,
                )
            )
            await session.flush()
            session.add(
                RunRow(
                    id=RUN_ID,
                    project_id=pid,
                    build_number="142",
                    branch="release/2026.12",
                    status="FAILED",
                    total_tests=120,
                    failed_tests=2,
                    broken_tests=1,
                    passed_tests=117,
                    pass_rate=97.5,
                )
            )
            await session.flush()
            case_id = uuid.uuid4()
            session.add(
                CaseRow(
                    id=case_id,
                    test_run_id=RUN_ID,
                    test_fingerprint="fp-pay",
                    test_name="test_pay",
                    status="FAILED",
                )
            )
            await session.flush()
            session.add(
                AIAnalysis(
                    test_case_id=case_id,
                    root_cause_summary="Tax applied twice",
                    failure_category="PRODUCT_BUG",
                    confidence_score=88,
                    is_flaky=False,
                    recommended_actions=["fix tax"],
                    evidence_references=[],
                )
            )
            session.add(
                ReleaseDecision(
                    test_run_id=RUN_ID,
                    recommendation="CONDITIONAL_GO",
                    risk_score=61,
                    blocking_issues=["tax"],
                )
            )
            session.add_all(
                [
                    FailureCluster(
                        test_run_id=RUN_ID,
                        cluster_id="cl_small",
                        label="Timeouts",
                        size=1,
                        representative_error="TimeoutError",
                    ),
                    FailureCluster(
                        test_run_id=RUN_ID,
                        cluster_id="cl_big",
                        label="Tax totals",
                        size=2,
                        representative_error="AssertionError: 40 != 44",
                    ),
                ]
            )
            await session.commit()
            yield SimpleNamespace(session=session, case_id=case_id)
        await engine.dispose()

    async def test_real_rows_replace_the_stored_layer_guesses(self, renderers, db):
        await get_run_mode_summary(
            RUN_ID, "developer", db.session, _Mongo(_Collection(_doc()))
        )
        (inputs,) = renderers["assembled_inputs"]

        assert inputs["run_data"] == {
            "build_number": "142",
            "branch": "release/2026.12",
            "total_tests": 120,
            "failed_tests": 2,
            "broken_tests": 1,
            "pass_rate": 97.5,
        }
        # The real analysis wins; the Mongo cause/trace fallbacks are not mixed in.
        assert list(inputs["analyses"]) == [str(db.case_id)]
        assert (
            inputs["analyses"][str(db.case_id)]["root_cause_summary"]
            == "Tax applied twice"
        )
        assert inputs["analyses"][str(db.case_id)]["failure_category"] == "PRODUCT_BUG"
        assert inputs["release_decision"] == {
            "recommendation": "CONDITIONAL_GO",
            "risk_score": 61,
            "blocking_issues": ["tax"],
        }
        # Biggest cluster first.
        assert [c["cluster_id"] for c in inputs["clusters"]] == ["cl_big", "cl_small"]


# ── get_run_mode_summary: no Mongo document ──────────────────────────────────


class TestModeSummaryPostgresFallback:
    async def test_no_stored_summary_serves_the_deterministic_fallback(
        self, monkeypatch
    ):
        from app.services import run_summary_service

        fallback = SimpleNamespace(
            executive_summary="2 of 10 tests failed.",
            markdown_report="## Summary\n2 of 10 tests failed.",
            generated_at="2026-12-16T09:00:00+00:00",
        )
        build = AsyncMock(return_value=(fallback, True))
        monkeypatch.setattr(
            run_summary_service, "build_fallback_summary_with_origin", build
        )
        db = object()

        out = await get_run_mode_summary(
            RUN_ID, "manager", db, _Mongo(_Collection(None))
        )

        build.assert_awaited_once_with(db, str(RUN_ID))
        assert out == {
            "test_run_id": str(RUN_ID),
            "mode": "manager",
            "executive_summary": "2 of 10 tests failed.",
            "markdown_report": "## Summary\n2 of 10 tests failed.",
            "layer1_executive": "2 of 10 tests failed.",
            "layer2_incident": None,
            "layer3_evidence": None,
            "layer4_action_plan": None,
            "fallback_used": True,
            "fallback_quotes_model_text": True,
            "generated_at": "2026-12-16T09:00:00+00:00",
            "citations": [],
            "similar_failures": [],
            "provenance": None,
        }

    async def test_the_fallback_is_counted_per_mode(self, monkeypatch):
        from app.core.metrics import summary_fallback_total
        from app.services import run_summary_service

        fallback = SimpleNamespace(
            executive_summary="s", markdown_report="m", generated_at=None
        )
        monkeypatch.setattr(
            run_summary_service,
            "build_fallback_summary_with_origin",
            AsyncMock(return_value=(fallback, False)),
        )
        before = summary_fallback_total.labels(mode="executive")._value.get()
        out = await get_run_mode_summary(
            RUN_ID, "nonsense", object(), _Mongo(_Collection(None))
        )
        assert out["mode"] == "executive" and out["fallback_quotes_model_text"] is False
        assert (
            summary_fallback_total.labels(mode="executive")._value.get() == before + 1
        )

    async def test_a_run_that_does_not_exist_raises(self, monkeypatch):
        from app.services import run_summary_service

        monkeypatch.setattr(
            run_summary_service,
            "build_fallback_summary_with_origin",
            AsyncMock(return_value=None),
        )
        with pytest.raises(ValueError, match=str(RUN_ID)):
            await get_run_mode_summary(
                RUN_ID, "developer", object(), _Mongo(_Collection(None))
            )
