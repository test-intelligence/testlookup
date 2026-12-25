"""Recall finds memories when it is asked for one kind of them.

``_query_similar_vectors`` sent ChromaDB a filter with two keys, the project and
the entity type. ChromaDB takes one operator at the top level and refused it, the
error was logged at debug level, and recall answered "nothing similar". Every
caller inside the app names a type, so no agent ever received a past failure. The
tests replaced the query with a mock and could not see it.

These run the real recall and its callers against a real in-process ChromaDB and
SQLite. Only the embedding model is replaced (no download): texts are close when
they share words.
"""
from __future__ import annotations

import logging
import re
import uuid
import zlib
from typing import Any
from unittest.mock import AsyncMock

import pytest

chromadb = pytest.importorskip("chromadb")

from chromadb.api.models.Collection import Collection  # noqa: E402
from chromadb.config import Settings as ChromaSettings  # noqa: E402
from chromadb.utils import embedding_functions  # noqa: E402
from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402

from app.agents import conversation  # noqa: E402
from app.agents.summary_agent import SummaryAgent  # noqa: E402
from app.models import postgres as models  # noqa: E402
from app.models.schemas import SimilarMemoryRecallRequest  # noqa: E402
from app.routers.agent_memory import recall_similar_memories  # noqa: E402
from app.services import agent_memory_service as memories  # noqa: E402
from app.services import chroma_collections as cc  # noqa: E402
from app.services.embedding_function import DEFAULT_EMBEDDER  # noqa: E402
from app.services.memory_recall import format_recall_lines, recall_failure_history  # noqa: E402
from tests.test_subject_erasure_service import _sqlite_safe, maker as _sqlite_maker  # noqa: E402

pytestmark = pytest.mark.regression

maker = pytest.fixture(name="maker")(_sqlite_maker.__wrapped__)  # type: ignore[attr-defined]

PROJECT, OTHER_PROJECT = uuid.uuid4(), uuid.uuid4()
CHECKOUT = "Checkout fails because the saved card token is null"


def _shared_words(_self: Any, input: list[str]) -> list[list[float]]:  # noqa: A002 - chromadb's argument name
    vectors = []
    for text in input:
        vector = [0.0] * 384
        for word in re.findall(r"\w+", text.lower()):
            vector[zlib.crc32(word.encode()) % 384] += 1.0
        vectors.append(vector)
    return vectors


@pytest.fixture
async def session(maker, monkeypatch):
    """Sessions on an empty database, next to a ChromaDB opened the way the app opens it."""
    monkeypatch.setattr(ONNXMiniLM_L6_V2, "__call__", _shared_words)
    # Creating a collection registers the app's function as "default": put chromadb's back.
    monkeypatch.setitem(
        embedding_functions.known_embedding_functions, "default",
        embedding_functions.known_embedding_functions.get("default"),
    )
    # The in-process store is shared by every client, so the collection carries a prefix of its own.
    generation = cc.Generation(f"t{uuid.uuid4().hex[:7]}", DEFAULT_EMBEDDER)
    monkeypatch.setattr(cc, "current_generations", AsyncMock(return_value=cc.Generations(generation, None, ())))
    client = chromadb.EphemeralClient(ChromaSettings(anonymized_telemetry=False))
    monkeypatch.setattr("app.db.chroma.get_configured_chroma_client", AsyncMock(return_value=client))

    async with maker.engine.begin() as conn:
        for model in (models.TestRun, models.TestCase, models.AgentMemoryEntry):
            _sqlite_safe(model.__table__, monkeypatch)
            await conn.execute(CreateTable(model.__table__, if_not_exists=True))  # some indexes are PostgreSQL's own
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", maker.session)
    monkeypatch.setattr(conversation, "AsyncSessionLocal", maker.session)
    yield maker.session
    for collection in client.list_collections():
        if collection.name.startswith(generation.prefix):
            client.delete_collection(collection.name)


async def remember(session: Any, signature: str, **values: Any) -> uuid.UUID:
    entry_id = uuid.uuid4()
    async with session() as db:
        await memories.persist_memory_entries(db, [{
            "id": entry_id, "project_id": PROJECT, "run_id": uuid.uuid4(), "entity_type": "analysis",
            "entity_id": str(uuid.uuid4()), "error_signature": signature, "failure_category": "PRODUCT_BUG",
            "root_cause_summary": signature, **values,
        }])
    return entry_id


async def failed_test(session: Any, name: str, project_id: uuid.UUID = PROJECT) -> str:
    run = models.TestRun(id=uuid.uuid4(), project_id=project_id, build_number="105")
    case = models.TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_name=name, test_fingerprint=name, status="FAILED",
    )
    async with session() as db:
        db.add_all([run, case])
        await db.commit()
    return str(case.id)


async def test_only_that_type_in_that_project_is_found(session):
    analysis = await remember(session, CHECKOUT)
    cluster = await remember(session, CHECKOUT, entity_type="cluster")
    await remember(session, CHECKOUT, project_id=OTHER_PROJECT)
    await remember(session, "DNS lookup of inventory timed out")

    async def recalled(entity_type: str | None) -> set[uuid.UUID]:
        async with session() as db:
            found = await memories.recall_similar(db, PROJECT, CHECKOUT, entity_type=entity_type)
        return {match["memory"].id for match in found}

    assert await recalled("analysis") == {analysis}
    assert await recalled("cluster") == {cluster}
    assert await recalled("ownership") == set()
    assert await recalled(None) == {analysis, cluster}


async def test_the_recall_route_answers_for_a_type(session):
    analysis = await remember(session, CHECKOUT)
    await remember(session, CHECKOUT, entity_type="cluster")

    async with session() as db:
        answer = await recall_similar_memories(
            PROJECT, SimilarMemoryRecallRequest(error_signature=CHECKOUT, entity_type="analysis"), None, db, None,
        )

    assert [result.memory.id for result in answer.results] == [analysis]
    assert answer.results[0].similarity == pytest.approx(1.0, abs=0.001)


async def test_agents_are_told_about_a_similar_past_failure(session):
    await remember(session, CHECKOUT)

    async with session() as db:
        recall = await recall_failure_history(db, PROJECT, error_text="the saved card token is null, checkout fails")

    [line] = format_recall_lines(recall)
    assert "similar past failure" in line and line.endswith(f"PRODUCT_BUG — {CHECKOUT}")


async def test_a_reworded_open_defect_is_found_as_a_duplicate(session):
    """The title comparison that ran instead does not see that these two are the same."""
    defect = str(uuid.uuid4())
    await remember(
        session, "Checkout fails: saved card token is null", entity_type="promoted_defect", entity_id=defect,
        payload={"promoted_defect_id": defect, "status": "open"},
    )

    async with session() as db:
        found = await memories.find_duplicate_defect_memory(db, PROJECT, "Null token on saved card: checkout fails")

    assert (found["found"], found["duplicate_defect_id"]) == (True, defect)
    assert found["retrieval_audit"]["retrieval_strategy"] == "canonical_agent_memory"


async def test_a_query_that_fails_is_logged_without_the_failure_text(session, monkeypatch, caplog):
    await remember(session, CHECKOUT)

    def refuse(_self: Any, **query: Any) -> None:
        raise ValueError(f"cannot search for {query['query_texts']}")

    monkeypatch.setattr(Collection, "query", refuse)
    with caplog.at_level(logging.DEBUG, logger="services.agent_memory"):
        async with session() as db:
            assert await memories.recall_similar(db, PROJECT, CHECKOUT, entity_type="analysis") == []

    [record] = [r for r in caplog.records if "query failed" in r.getMessage()]
    # The app's log format drops ``extra`` fields, so the type has to be in the message.
    assert record.levelno == logging.WARNING and "ValueError" in record.getMessage()
    assert "card token" not in caplog.text


# -- What the callers do with memories, now that they receive some ------------


async def similar_failures(monkeypatch, searched: AsyncMock) -> list[str]:
    monkeypatch.setattr("app.services.semantic_search.semantic_search", searched)
    items = await SummaryAgent()._fetch_similar_failures(
        run_data={}, analyses={"1": {"root_cause_summary": CHECKOUT, "confidence_score": 90}},
        state={"project_id": str(PROJECT)},
    )
    return [item["test_name"] for item in items]


async def test_the_summary_names_the_tests_of_past_failures(session, monkeypatch):
    """The report prints these names. A memory holds the test's id only."""
    await remember(session, CHECKOUT, entity_id=await failed_test(session, "test_pay_with_saved_card"))
    searched = AsyncMock(return_value=([{"test_name": "from the search index"}], 1, 1))

    assert await similar_failures(monkeypatch, searched) == ["test_pay_with_saved_card"]
    searched.assert_not_awaited()


async def test_the_summary_searches_the_index_when_no_past_failure_has_a_name(session, monkeypatch):
    await remember(session, CHECKOUT)  # its test is gone
    await remember(session, CHECKOUT, entity_id="not-a-test-id")
    elsewhere = await failed_test(session, "test_of_another_project", OTHER_PROJECT)
    await remember(session, CHECKOUT, entity_id=elsewhere)
    searched = AsyncMock(return_value=([{"test_name": "from the search index"}], 1, 1))

    assert await similar_failures(monkeypatch, searched) == ["from the search index"]


async def test_recalled_text_is_cleaned_before_it_reaches_the_chat_prompt(session):
    """It goes into the system prompt, and it was written from an uploaded failure."""
    await failed_test(session, "test_pay_with_saved_card")
    question = "why does test_pay_with_saved_card fail"
    await remember(session, question, root_cause_summary="The proxy has to act as a cache for card tokens")

    report = await conversation.ConversationAgent()._fetch_fingerprint_recall(question, PROJECT)

    assert "similar past failure" in report
    assert "The proxy has to [SANITIZED_INPUT]cache for card tokens" in report
