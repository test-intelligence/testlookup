"""ConversationAgent's history, retry and turn-lock helpers on real tables.

The chat stream tests replace these helpers; here they run against an
in-memory SQLite database built from the real ORM models, with two chat
sessions and two projects holding look-alike rows so a missing filter shows.

Scales, read from ``app/agents/conversation.py`` (not inferred from names):
``_COMPRESS_AFTER`` = 20 user+assistant *messages* (not tokens),
``_HISTORY_TAIL`` = 6 messages kept verbatim, ``_COMPRESS_DEBOUNCE_SECONDS`` =
300 seconds, ``_MAX_MESSAGE_LENGTH`` = 50,000 characters. The turn lock lives
in Redis for ``CHAT_TURN_TIMEOUT_SECONDS`` + 30 seconds.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("aiosqlite")
pytest.importorskip("langchain_core")

from sqlalchemy import DateTime, select  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402
from sqlalchemy.types import TypeDecorator  # noqa: E402

from app.agents import conversation as conv  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.models import postgres as m  # noqa: E402


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):  # noqa: ANN001, ANN202
    return "JSON"


def _now() -> datetime:
    # Read at call time, never at import: in the full suite a test runs long
    # after collection, and a module-level "now" made a 240-second-old summary
    # look 45 minutes old, so the debounce case failed for the wrong reason.
    return datetime.now(timezone.utc).replace(microsecond=0)


class _AwareUTC(TypeDecorator):
    """``timestamptz`` as PostgreSQL returns it: timezone-aware.

    SQLite hands ``DateTime(timezone=True)`` back naive, and compression's
    debounce subtracts it from an aware ``now``. Without this the subtraction
    raises inside compression's catch-all and every "skipped" case passes for
    the wrong reason.
    """

    impl = DateTime
    cache_ok = True

    def process_result_value(self, value, dialect):  # noqa: ANN001, ANN201
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class World:
    def __init__(self, maker) -> None:
        self.maker = maker
        self.project_a = uuid.uuid4()
        self.project_b = uuid.uuid4()
        self.session_a = uuid.uuid4()
        self.session_b = uuid.uuid4()

    async def add(self, *rows):
        async with self.maker() as db:
            db.add_all(rows)
            await db.commit()

    async def message(self, session, role, content, *, seconds_ago, sources=None):
        row = m.ChatMessage(
            id=uuid.uuid4(),
            session_id=session,
            role=role,
            content=content,
            sources=sources,
            created_at=_now() - timedelta(seconds=seconds_ago),
        )
        await self.add(row)
        return row

    async def turns(self, session, count, *, start_seconds_ago=10_000):
        """``count`` alternating user/assistant messages, oldest first."""
        rows = []
        for i in range(count):
            role = "user" if i % 2 == 0 else "assistant"
            rows.append(
                await self.message(
                    session, role, f"{role} message {i:02d}", seconds_ago=start_seconds_ago - i
                )
            )
        return rows

    async def rows(self, session, role=None):
        async with self.maker() as db:
            query = select(m.ChatMessage).where(m.ChatMessage.session_id == session)
            if role:
                query = query.where(m.ChatMessage.role == role)
            return (await db.execute(query.order_by(m.ChatMessage.created_at))).scalars().all()


@pytest.fixture
async def world(monkeypatch):
    monkeypatch.setattr(m.ChatMessage.__table__.c.created_at, "type", _AwareUTC())
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        for model in (m.Project, m.TestRun, m.TestCase, m.ChatMessage):
            await conn.execute(CreateTable(model.__table__, if_not_exists=True))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(conv, "AsyncSessionLocal", maker)
    # Compression remembers the last transcript per session in a module dict.
    monkeypatch.setattr(conv, "_LAST_COMPRESSION_HASH", {})
    yield World(maker)
    await engine.dispose()


@pytest.fixture
def agent() -> conv.ConversationAgent:
    return conv.ConversationAgent()


# ── _text_of ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("plain", "plain"),
        ("", ""),
        (["a", "b"], "ab"),
        (
            [
                {"type": "text", "text": "Hello "},
                {"type": "tool_use", "text": "never shown"},
                {"type": "text", "text": None},
                "world",
                42,
            ],
            "Hello world",
        ),
        ([], ""),
        (None, ""),
        ({"type": "text", "text": "a dict is not a list"}, ""),
    ],
)
def test_text_of(content, expected) -> None:
    assert conv._text_of(content) == expected


# ── the turn lock ─────────────────────────────────────────────────────────────


class FakeRedis:
    """The four commands the lock uses, with SET NX semantics."""

    def __init__(self, *, as_bytes: bool = False) -> None:
        self.store: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.as_bytes = as_bytes

    async def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        self.ttl[key] = ex
        return True

    async def get(self, key):
        value = self.store.get(key)
        return value.encode() if (value is not None and self.as_bytes) else value

    async def delete(self, key):
        self.store.pop(key, None)
        self.ttl.pop(key, None)


@pytest.fixture
def redis(monkeypatch) -> FakeRedis:
    from app.db import redis_client

    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    return fake


async def test_a_second_turn_in_the_same_conversation_is_refused(redis) -> None:
    first = await conv._acquire_turn_lock("chat-1")

    assert first
    assert await conv._acquire_turn_lock("chat-1") is None
    assert redis.ttl[conv._TURN_LOCK_PREFIX + "chat-1"] == int(settings.CHAT_TURN_TIMEOUT_SECONDS) + 30


async def test_another_conversation_has_its_own_lock(redis) -> None:
    first = await conv._acquire_turn_lock("chat-1")
    other = await conv._acquire_turn_lock("chat-2")

    assert first and other and first != other


async def test_release_by_the_holder_frees_the_conversation(redis) -> None:
    token = await conv._acquire_turn_lock("chat-1")
    await conv._release_turn_lock("chat-1", token)

    assert await conv._acquire_turn_lock("chat-1")


async def test_release_with_a_stale_token_keeps_the_new_holder(redis) -> None:
    # Turn 1's lock expired and turn 2 took the conversation; turn 1's late
    # release must not free turn 2's lock.
    stale = await conv._acquire_turn_lock("chat-1")
    await redis.delete(conv._TURN_LOCK_PREFIX + "chat-1")
    holder = await conv._acquire_turn_lock("chat-1")

    await conv._release_turn_lock("chat-1", stale)

    assert redis.store[conv._TURN_LOCK_PREFIX + "chat-1"] == holder
    assert await conv._acquire_turn_lock("chat-1") is None


async def test_release_reads_a_bytes_token(monkeypatch) -> None:
    from app.db import redis_client

    fake = FakeRedis(as_bytes=True)
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    token = await conv._acquire_turn_lock("chat-1")

    await conv._release_turn_lock("chat-1", token)

    assert fake.store == {}


async def test_release_of_a_free_conversation_is_a_no_op(redis) -> None:
    await conv._release_turn_lock("chat-1", "nobody")
    assert redis.store == {}


async def test_the_lock_fails_open_without_redis(monkeypatch) -> None:
    from app.db import redis_client

    def broken():
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_client, "get_redis", broken)

    first = await conv._acquire_turn_lock("chat-1")
    second = await conv._acquire_turn_lock("chat-1")
    assert first and second, "a lock-store outage must not stop chat"
    await conv._release_turn_lock("chat-1", first)  # must not raise


# ── lookups ───────────────────────────────────────────────────────────────────


async def _project(world, pid, name):
    await world.add(m.Project(id=pid, name=name, slug=f"slug-{pid.hex[:8]}"))


async def _run_with(world, project, *names):
    run = m.TestRun(id=uuid.uuid4(), project_id=project, build_number="1", status="FAILED")
    cases = [
        m.TestCase(
            id=uuid.uuid4(),
            test_run_id=run.id,
            test_name=name,
            test_fingerprint=f"fp-{name}",
            status="FAILED",
        )
        for name in names
    ]
    await world.add(run, *cases)


async def test_existing_tests_are_only_the_projects_own(world, agent) -> None:
    await _run_with(world, world.project_a, "test_login", "test_logout")
    await _run_with(world, world.project_b, "test_checkout", "test_login")

    found = await agent._existing_tests(
        ["test_login", "test_checkout", "test_missing"], world.project_a
    )

    assert found == {"test_login"}


async def test_existing_tests_with_no_candidates_skip_the_database(world, agent, monkeypatch) -> None:
    def no_db():
        raise AssertionError("no candidates must not open a session")

    monkeypatch.setattr(conv, "AsyncSessionLocal", no_db)
    assert await agent._existing_tests([], world.project_a) == set()


async def test_existing_tests_lookup_failure_is_empty(world, agent, monkeypatch) -> None:
    def broken():
        raise RuntimeError("db down")

    monkeypatch.setattr(conv, "AsyncSessionLocal", broken)
    assert await agent._existing_tests(["test_login"], world.project_a) == set()


async def test_project_name_reads_the_named_project(world, agent) -> None:
    await _project(world, world.project_a, "Payments")
    await _project(world, world.project_b, "Search")

    assert await agent._fetch_project_name(world.project_a) == "Payments"
    assert await agent._fetch_project_name(uuid.uuid4()) is None
    assert await agent._fetch_project_name(None) is None


async def test_previous_answer_is_the_last_one_before_the_question(world, agent) -> None:
    await world.message(world.session_a, "user", "q1", seconds_ago=50)
    await world.message(world.session_a, "assistant", "answer one", seconds_ago=40)
    question = await world.message(world.session_a, "user", "q2", seconds_ago=30)
    await world.message(world.session_a, "assistant", "answer two", seconds_ago=20)
    # Another conversation's newer answer must never be read.
    await world.message(world.session_b, "assistant", "other chat", seconds_ago=35)

    assert await agent._previous_answer(world.session_a, str(question.id)) == "answer one"
    assert await agent._previous_answer(world.session_a, None) == "answer two"
    assert await agent._previous_answer(uuid.uuid4(), None) == ""


async def test_previous_answer_with_a_bad_id_is_empty(world, agent) -> None:
    await world.message(world.session_a, "assistant", "answer", seconds_ago=20)
    assert await agent._previous_answer(world.session_a, "not-a-uuid") == ""


# ── retry ─────────────────────────────────────────────────────────────────────

STOPPED = [{"type": "meta", "status": "stopped"}]


async def test_retry_of_an_unanswered_question(world, agent) -> None:
    await world.message(world.session_a, "user", "old", seconds_ago=60)
    await world.message(world.session_a, "assistant", "old answer", seconds_ago=50)
    question = await world.message(world.session_a, "user", "why did build 7 fail?", seconds_ago=10)

    content, qid = await agent._prepare_retry(world.session_a)

    assert (content, qid) == ("why did build 7 fail?", question.id)


async def test_retry_replaces_a_stopped_partial_answer(world, agent) -> None:
    await world.message(world.session_a, "user", "q", seconds_ago=30)
    await world.message(world.session_a, "assistant", "half an ans", seconds_ago=20, sources=STOPPED)
    await world.message(world.session_b, "assistant", "other", seconds_ago=5, sources=STOPPED)

    content, _ = await agent._prepare_retry(world.session_a)

    assert content == "q"
    assert [r.role for r in await world.rows(world.session_a)] == ["user"]
    assert len(await world.rows(world.session_b)) == 1


async def test_retry_refuses_an_answered_question(world, agent) -> None:
    await world.message(world.session_a, "user", "q", seconds_ago=30)
    await world.message(world.session_a, "assistant", "full answer", seconds_ago=20)

    with pytest.raises(conv.ChatTurnError) as err:
        await agent._prepare_retry(world.session_a)

    assert err.value.code == "nothing_to_retry"
    assert err.value.retryable is False
    assert len(await world.rows(world.session_a)) == 2


async def test_retry_refuses_when_a_stopped_and_a_full_answer_exist(world, agent) -> None:
    await world.message(world.session_a, "user", "q", seconds_ago=30)
    await world.message(world.session_a, "assistant", "partial", seconds_ago=25, sources=STOPPED)
    await world.message(world.session_a, "assistant", "full", seconds_ago=20)

    with pytest.raises(conv.ChatTurnError):
        await agent._prepare_retry(world.session_a)
    assert len(await world.rows(world.session_a)) == 3


async def test_retry_without_any_question(world, agent) -> None:
    await world.message(world.session_b, "user", "someone else's", seconds_ago=5)

    with pytest.raises(conv.ChatTurnError, match="no question to retry"):
        await agent._prepare_retry(world.session_a)


# ── saving ────────────────────────────────────────────────────────────────────


async def test_save_message_redacts_and_persists(world, agent) -> None:
    saved = await agent._save_message(
        world.session_a, "assistant", "use password=hunter2secret", sources=[{"type": "test_run"}]
    )

    row = (await world.rows(world.session_a))[0]
    assert "hunter2secret" not in row.content
    assert "[REDACTED]" in row.content
    assert saved["content"] == row.content
    assert saved["id"] == str(row.id)
    assert saved["role"] == "assistant"
    assert saved["sources"] == [{"type": "test_run"}]


async def test_save_message_truncates_at_the_cap(world, agent) -> None:
    long = "x" * (conv._MAX_MESSAGE_LENGTH + 10)
    saved = await agent._save_message(world.session_a, "user", long, sources=None)

    assert saved["content"].startswith("x" * conv._MAX_MESSAGE_LENGTH)
    assert "x" * (conv._MAX_MESSAGE_LENGTH + 1) not in saved["content"]
    assert saved["content"].endswith("[Message truncated — exceeded maximum length]")


async def test_save_message_at_the_cap_is_kept_whole(world, agent) -> None:
    exact = "y" * conv._MAX_MESSAGE_LENGTH
    saved = await agent._save_message(world.session_a, "user", exact, sources=None)
    assert saved["content"] == exact


# ── history compression ───────────────────────────────────────────────────────


class ScriptedLLM:
    def __init__(self, reply="SUMMARY: builds 1-9 discussed", *, delay=0.0) -> None:
        self.reply = reply
        self.delay = delay
        self.prompts: list[str] = []

    async def ainvoke(self, messages):
        self.prompts.append(messages[0].content)
        if self.delay:
            await asyncio.sleep(self.delay)
        return SimpleNamespace(content=self.reply)


@pytest.fixture
def llm(monkeypatch) -> ScriptedLLM:
    fake = ScriptedLLM()

    async def get_llm():
        return fake

    monkeypatch.setattr(conv, "get_llm", get_llm)
    return fake


async def test_no_compression_below_the_threshold(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER - 1)

    await agent._maybe_compress_history(world.session_a)

    assert llm.prompts == []
    assert await world.rows(world.session_a, "summary") == []


async def test_compression_at_the_threshold_summarises_all_but_the_tail(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER)
    # Another conversation's messages are not part of this transcript.
    await world.message(world.session_b, "user", "OTHER CHAT SECRET", seconds_ago=20_000)

    await agent._maybe_compress_history(world.session_a)

    (summary,) = await world.rows(world.session_a, "summary")
    assert summary.content == llm.reply
    (prompt,) = llm.prompts
    older = conv._COMPRESS_AFTER - conv._HISTORY_TAIL
    for i in range(older):
        assert f"message {i:02d}" in prompt
    for i in range(older, conv._COMPRESS_AFTER):
        assert f"message {i:02d}" not in prompt, "the recent tail stays verbatim, not summarised"
    assert "USER: user message 00" in prompt
    assert "OTHER CHAT SECRET" not in prompt


async def test_summary_messages_do_not_count_towards_the_threshold(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER - 1)
    await world.message(world.session_a, "summary", "old summary", seconds_ago=100_000)

    await agent._maybe_compress_history(world.session_a)

    assert llm.prompts == []


async def test_a_recent_summary_debounces_compression(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER + 4)
    await world.message(
        world.session_a, "summary", "fresh", seconds_ago=conv._COMPRESS_DEBOUNCE_SECONDS - 60
    )

    await agent._maybe_compress_history(world.session_a)

    assert llm.prompts == []


async def test_an_old_summary_does_not_block_compression(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER + 4)
    await world.message(
        world.session_a, "summary", "stale", seconds_ago=conv._COMPRESS_DEBOUNCE_SECONDS + 60
    )

    await agent._maybe_compress_history(world.session_a)

    assert len(llm.prompts) == 1
    assert len(await world.rows(world.session_a, "summary")) == 2


async def test_an_unchanged_transcript_is_not_summarised_twice(world, agent, llm) -> None:
    await world.turns(world.session_a, conv._COMPRESS_AFTER)
    await agent._maybe_compress_history(world.session_a)
    # Make the first summary old enough to pass the debounce: only the
    # transcript hash may stop the second call.
    async with world.maker() as db:
        row = (
            await db.execute(select(m.ChatMessage).where(m.ChatMessage.role == "summary"))
        ).scalar_one()
        row.created_at = _now() - timedelta(seconds=conv._COMPRESS_DEBOUNCE_SECONDS + 60)
        await db.commit()

    await agent._maybe_compress_history(world.session_a)

    assert len(llm.prompts) == 1


async def test_compression_times_out_to_a_deterministic_summary(world, agent, monkeypatch) -> None:
    slow = ScriptedLLM(delay=5.0)

    async def get_llm():
        return slow

    monkeypatch.setattr(conv, "get_llm", get_llm)
    monkeypatch.setattr(conv, "llm_call_timeout", lambda _llm, cap: 0.05)
    rows = []
    texts = ["the build failed", "it is flaky", "plain chat"] + ["more"] * (conv._COMPRESS_AFTER - 3)
    for i, text in enumerate(texts):
        rows.append(
            await world.message(
                world.session_a, "user" if i % 2 == 0 else "assistant", text, seconds_ago=10_000 - i
            )
        )

    await agent._maybe_compress_history(world.session_a)

    (summary,) = await world.rows(world.session_a, "summary")
    older = conv._COMPRESS_AFTER - conv._HISTORY_TAIL
    assert f"{older} messages compressed" in summary.content
    assert "Topics discussed: build, fail, flaky" in summary.content


async def test_compression_failure_is_silent_and_saves_nothing(world, agent, monkeypatch) -> None:
    async def get_llm():
        raise RuntimeError("no model")

    monkeypatch.setattr(conv, "get_llm", get_llm)
    await world.turns(world.session_a, conv._COMPRESS_AFTER)

    await agent._maybe_compress_history(world.session_a)  # must not raise

    assert await world.rows(world.session_a, "summary") == []
