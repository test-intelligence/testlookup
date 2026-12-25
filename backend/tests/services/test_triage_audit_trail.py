"""What the triage agent stores about a run of itself (``app/services/agent.py``)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import agent


@pytest.fixture
def stored(monkeypatch):
    saved = {}

    class Collection:
        async def update_one(self, query, update, upsert=False):
            assert upsert, "the first analysis of a test has no document to update"
            saved.setdefault(query["test_case_id"], {}).update(update["$set"])

    class Database:
        def __getitem__(self, _name):
            return Collection()

    monkeypatch.setattr(agent, "get_mongo_db", Database)
    return saved


def step(tool, observation):
    return SimpleNamespace(tool=tool), observation


async def test_the_trail_names_the_tools_and_hides_personal_data(stored):
    await agent._store_audit_trail("tc", "ask user@example.com", {"failure_category": "FLAKY", "confidence_score": 7},
                                   [step("history", "failed for user@example.com"), step("logs", "ok")])
    row = stored["tc"]
    assert [s["tool"] for s in row["intermediate_steps"]] == ["history", "logs"]
    assert row["analysis"]["failure_category"] == "FLAKY"
    assert "user@example.com" not in str(row)


async def test_a_later_analysis_replaces_the_first_and_steps_are_capped(stored):
    await agent._store_audit_trail("tc", "one", {"failure_category": "FLAKY"}, [])
    await agent._store_audit_trail("tc", "two", {"failure_category": "PRODUCT_BUG"}, [step("t", "x")] * 101)
    assert stored["tc"]["analysis"]["failure_category"] == "PRODUCT_BUG"
    assert len(stored["tc"]["intermediate_steps"]) == 100


async def test_an_analysis_too_large_to_store_keeps_its_verdict_and_says_it_was_cut(stored):
    await agent._store_audit_trail("tc", "p", {"failure_category": "FLAKY", "confidence_score": 7,
                                               "root_cause_summary": "word " * 200_000}, [])
    assert stored["tc"]["analysis"] == {"failure_category": "FLAKY", "confidence_score": 7,
                                        "requires_human_review": True, "audit_truncated": True}
