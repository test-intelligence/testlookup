"""Search collections belong to a "generation": one embedder and one name prefix.

Every search asks which generation is in use, opens its collections with that generation's own embedder, and an
administrator's change copies the documents into a new one. A wrong answer here searches vectors of another model, or
switches to a collection that was never filled.
"""
from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.services import chroma_collections as cc
from app.services import embedding_function
from app.services.embedding_function import DEFAULT_EMBEDDER, OPENAI_OFFLINE_REFUSED, EmbedderRefused, EmbedderSpec
from app.services.embedding_index_state import DEFAULT_STATE, stage_state
from tests.integration_world_fakes import open_world
from tests.session_factory_fakes import use_sessions

OLLAMA = cc.Generation("", EmbedderSpec("ollama", "nomic-embed-text"))
OPENAI = cc.Generation("", EmbedderSpec("openai", "text-embedding-3-small"))
PREFIXED = cc.Generation("demo", DEFAULT_EMBEDDER)       # the bundled embedder under other names

# ── Which generation is in use ───────────────────────────────────────────


class Cache:
    """The shared cache, until it is ``down``."""

    def __init__(self) -> None:
        self.values, self.down = {}, False

    def _reach(self) -> None:
        if self.down:
            raise ConnectionError("the cache is down")

    async def get(self, key):
        self._reach()
        return self.values.get(key)

    async def setex(self, key, seconds, value):
        self._reach()
        self.values[key] = value

    async def delete(self, key):
        self._reach()
        self.values.pop(key, None)


@pytest.fixture
async def index(monkeypatch):
    """The stored state on a real table. ``switch_to`` is another process's change: it touches nothing in this one."""
    cache = Cache()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: cache)
    cc.reset_generations_memo()
    async with open_world() as maker:
        use_sessions(monkeypatch, maker)

        async def switch_to(generation):
            from app.models.postgres import AppSetting

            async with maker() as db:
                row = await db.get(AppSetting, "embedding_index")
                stage_state(db, row, replace(DEFAULT_STATE, active=generation.as_dict()), actor_id=None)
                await db.commit()

        yield SimpleNamespace(cache=cache, switch_to=switch_to)
    cc.reset_generations_memo()


async def in_use() -> cc.Generation:
    return (await cc.current_generations()).active


@pytest.mark.parametrize("cache_down", [False, True])
async def test_a_switch_is_seen_once_the_copies_of_the_old_answer_are_dropped(index, cache_down):
    await index.switch_to(OLLAMA)
    assert await in_use() == OLLAMA
    index.cache.down = cache_down
    await index.switch_to(PREFIXED)
    assert await in_use() == OLLAMA, "the answer is kept for a short time"

    await cc.invalidate_generations_cache()

    assert await in_use() == PREFIXED


async def test_the_other_processes_read_the_new_generation_from_the_shared_cache(index):
    await index.switch_to(OLLAMA)
    await in_use()
    cc.reset_generations_memo()             # a process that has not asked before
    await index.switch_to(PREFIXED)
    assert await in_use() == OLLAMA, "the shared copy was not used"


# ── The embedder a generation is opened with ─────────────────────────────


@pytest.fixture
def ai(monkeypatch):
    """The effective AI configuration (change it in a test), and what the embedder builder is given."""
    settings = {"provider": "ollama", "base_url": "http://ollama.internal:11434", "offline_mode": False,
                "openai_api_key": "first key"}

    async def effective():
        return dict(settings)

    monkeypatch.setattr("app.services.ai_config_resolver.get_effective_ai_config", effective)
    embedding_function.clear_embedding_function_cache()
    yield settings
    embedding_function.clear_embedding_function_cache()


async def test_the_bundled_embedder_needs_no_configuration(monkeypatch):
    async def unreadable():
        raise ConnectionError("no configuration")

    monkeypatch.setattr("app.services.ai_config_resolver.get_effective_ai_config", unreadable)
    assert await cc.embedding_function_for(PREFIXED) is None


async def test_the_embedder_is_built_for_this_deployment_and_gets_a_key_only_if_it_uses_one(ai, monkeypatch):
    built = []
    monkeypatch.setattr(embedding_function, "get_chroma_embedding_function",
                        lambda spec, **given: built.append((spec.key, given)) or f"embedder for {spec.key}")

    assert await cc.embedding_function_for(OLLAMA) == "embedder for ollama:nomic-embed-text"
    assert await cc.embedding_function_for(OPENAI) == "embedder for openai:text-embedding-3-small"

    where = {"offline": False, "ollama_base_url": "http://ollama.internal:11434"}
    assert built == [("ollama:nomic-embed-text", {**where, "openai_api_key": None}),
                     ("openai:text-embedding-3-small", {**where, "openai_api_key": "first key"})]


async def test_an_embedder_is_built_once_and_again_when_its_key_changes(ai):
    first = await cc.embedding_function_for(OPENAI)
    assert first.get_config()["model_name"] == "text-embedding-3-small"
    assert await cc.embedding_function_for(OPENAI) is first

    ai["openai_api_key"] = "second key"
    assert await cc.embedding_function_for(OPENAI) is not first


@pytest.mark.parametrize("offline", [True, None])
async def test_a_hosted_embedder_is_refused_offline_and_offline_is_assumed_when_nothing_says(ai, offline):
    await cc.embedding_function_for(OPENAI)
    ai.pop("offline_mode") if offline is None else ai.update(offline_mode=offline)
    with pytest.raises(EmbedderRefused, match=OPENAI_OFFLINE_REFUSED):
        await cc.embedding_function_for(OPENAI)


# ── Copying a family into a new generation ───────────────────────────────


class Collection:
    """``rows`` is {id: (document, vector)}; a write without vectors embeds the documents."""

    def __init__(self, rows=None) -> None:
        self.rows = dict(rows or {})

    def get(self, ids=None, limit=None, offset=0, include=()):
        names = [name for name in sorted(self.rows) if ids is None or name in ids][offset:]
        names = names if limit is None else names[:limit]
        page = {"ids": names}
        for position, field in enumerate(("documents", "embeddings")):
            if field in include:
                page[field] = [self.rows[name][position] for name in names]
        return page

    def upsert(self, ids, documents=None, embeddings=None, metadatas=None):
        documents = documents or [None] * len(ids)
        self.rows.update(zip(ids, zip(documents, embeddings or [f"vector of {text}" for text in documents])))


class SearchServer:
    def __init__(self, broken=False, **collections) -> None:
        self.collections, self.broken = {name: Collection(rows) for name, rows in collections.items()}, broken

    def get_collection(self, name, **_opened_with):
        if self.broken:
            raise ConnectionError("the search server cannot be reached")
        if name not in self.collections:
            raise ValueError(f"Collection {name} does not exist.")
        return self.collections[name]

    def get_or_create_collection(self, name, **_opened_with):
        return self.collections.setdefault(name, Collection())

    def list_collections(self):
        return list(self.collections)

    def delete_collection(self, name):
        del self.collections[name]


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(cc, "COPY_PAGE", 2)


async def copy(server, target, *, base="knowledge_chunks", offset=0, seconds=60):
    return await cc.copy_family(server, base, source=cc.LEGACY_GENERATION, target=target, offset=offset,
                                deadline=time.monotonic() + seconds)


FOUR = {name: (f"text {name}", f"vector {name}") for name in "abcd"}


async def test_a_copy_out_of_time_is_continued_from_where_it_stopped():
    server = SearchServer(knowledge_chunks=FOUR)
    assert await copy(server, PREFIXED, seconds=-1) == (2, False)
    assert sorted(server.collections["demo_knowledge_chunks"].rows) == ["a", "b"]

    assert await copy(server, PREFIXED, offset=2) == (2, True)
    assert server.collections["demo_knowledge_chunks"].rows == FOUR


async def test_another_embedder_embeds_the_text_again_and_leaves_out_what_has_none(ai, monkeypatch):
    monkeypatch.setattr(embedding_function, "get_chroma_embedding_function", lambda spec, **given: "an embedder")
    server = SearchServer(knowledge_chunks={"a": ("text a", "old a"), "b": (None, "old b"), "c": ("", "old c")})
    await copy(server, OLLAMA)
    name = cc.collection_name("knowledge_chunks", generation=OLLAMA)
    assert server.collections[name].rows == {"a": ("text a", "vector of text a")}


async def test_the_same_embedder_leaves_out_a_document_without_a_vector():
    server = SearchServer(knowledge_chunks={"a": ("text a", "vector a"), "b": ("text b", None)})
    await copy(server, PREFIXED)
    assert server.collections["demo_knowledge_chunks"].rows == {"a": ("text a", "vector a")}


async def test_a_family_that_was_never_filled_has_nothing_to_copy():
    server = SearchServer()
    assert await copy(server, PREFIXED) == (0, True)
    assert await cc.source_count(server, "knowledge_chunks", source=cc.LEGACY_GENERATION) == 0
    assert server.collections == {}


async def test_a_server_that_cannot_be_reached_is_not_an_empty_family():
    """Read as empty, the build would finish and searches would switch to a collection without documents."""
    with pytest.raises(ConnectionError):
        await copy(SearchServer(broken=True, knowledge_chunks=FOUR), PREFIXED)


@pytest.mark.parametrize("base", ["test_case_search", "ai_analysis_cache", "dupdetect"])
async def test_a_family_that_is_rebuilt_another_way_is_not_copied(base):
    server = SearchServer(**{base: FOUR})
    with pytest.raises(ValueError, match=base):
        await copy(server, PREFIXED, base=base)
    assert list(server.collections) == [base]


# ── Removing an old generation ───────────────────────────────────────────

PROJECT = "5f0c2a51-0000-4000-8000-000000000001"


async def test_only_the_collections_of_the_old_generation_are_removed():
    old = cc.collection_name("knowledge_chunks", generation=OLLAMA)
    old_of_a_project = cc.collection_name("ai_analysis_cache", project_id=PROJECT, generation=OLLAMA)
    tag = OLLAMA.embedder_tag
    others = ["knowledge_chunks", f"ai_analysis_cache_{PROJECT}", "ai_analysis_cache_a-project", "demo_knowledge_chunks",
              "another_application", f"another_application__{tag}", f"ai_analysis_cache__{tag}", f"dupdetect__{tag}"]
    server = SearchServer(**dict.fromkeys([old, *others, old_of_a_project]))

    assert await cc.drop_generation(server, OLLAMA) == 2

    assert list(server.collections) == others


async def test_removing_the_first_generation_leaves_what_it_does_not_own():
    others = ["ai_analysis_cache", "another_application", "demo_knowledge_chunks"]
    server = SearchServer(**dict.fromkeys(["knowledge_chunks", *others, f"ai_analysis_cache_{PROJECT}"]))
    assert await cc.drop_generation(server, cc.LEGACY_GENERATION) == 2
    assert list(server.collections) == others
