"""A Jira epic as a knowledge source: which child issues are read, and what a failed child search does.

The epic and its children are indexed as one text (``JiraKnowledgeConnector.fetch_content``). The rule that
children come from the epic's own Jira project is in
``tests/regression/test_jira_knowledge_sources_follow_the_project_key.py``.
"""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.services.connectors import jira_connector
from app.services.connectors.base import ConnectorFetchError
from app.services.connectors.jira_connector import JiraKnowledgeConnector
from tests.integration_world_fakes import Wire

SET_UP = {"domain": "acme.jira.test", "email": "bot@acme.test", "api_token": "not-a-real-token"}
EPIC = {"key": "PAY-1", "fields": {"summary": "Refunds", "issuetype": {"name": "Epic"}, "status": {"name": "Open"}}}


def doc(*blocks: dict) -> dict:
    return {"type": "doc", "content": list(blocks)}


def paragraph(text: str) -> dict:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


@pytest.fixture
def jira(monkeypatch):
    """``jira.epic`` and ``jira.children`` are Jira's two answers; ``jira.asked`` is what was requested."""
    world = SimpleNamespace(epic=httpx.Response(200, json=EPIC), children=httpx.Response(200, json={"issues": []}))

    def answer(request):
        reply = world.children if "/search/" in request.url.path else world.epic
        if isinstance(reply, Exception):
            raise reply
        return reply

    wire = Wire(answer)
    world.asked = wire.requests
    monkeypatch.setattr(jira_connector, "get_integration_http_client", lambda *_scope: wire.client())
    monkeypatch.setattr(jira_connector.settings, "AI_OFFLINE_MODE", False)
    return world


async def read_epic() -> str:
    connector = JiraKnowledgeConnector().with_config(SET_UP)
    return (await connector.fetch_content("https://acme.jira.test/browse/PAY-1")).raw_text


async def test_the_children_are_part_of_the_epics_text(jira):
    steps = {"type": "orderedList", "content": [{"type": "listItem", "content": [paragraph("Ask")]}]}
    jira.children = httpx.Response(200, json={"issues": [
        {"key": "PAY-2", "fields": {"summary": "Partial refund", "issuetype": {"name": "Story"},
                                    "status": {"name": "Done"}, "description": doc(paragraph("Within 14 days."), steps)}},
        {"key": "PAY-3", "fields": {"summary": "Fees", "issuetype": None, "status": None, "description": None}},
        {"key": "PAY-4", "fields": {"summary": "Long", "description": doc(paragraph("x" * 1500))}},
        {"key": "PAY-5", "fields": {"summary": "Blank", "description": doc(paragraph("  "))}},
    ]})

    epic, children = (await read_epic()).split("\n\n## Epic Child Issues\n\n")

    assert epic.startswith("# PAY-1: Refunds\n")
    assert children.split("\n") == [
        "### PAY-2: Partial refund", "**Type:** Story | **Status:** Done", "", "Within 14 days.", "- Ask", "", "",
        "### PAY-3: Fees", "**Type:**  | **Status:** ", "", "",
        "### PAY-4: Long", "**Type:**  | **Status:** ", "", "x" * 1000, "",
        "### PAY-5: Blank", "**Type:**  | **Status:** ", "", "",
    ]


async def test_an_epic_without_children_has_no_empty_chapter(jira):
    assert "Epic Child Issues" not in await read_epic()


async def test_only_an_epic_is_searched_for_children(jira):
    jira.epic = httpx.Response(200, json={"key": "PAY-1", "fields": {**EPIC["fields"], "issuetype": {"name": "Story"}}})
    await read_epic()
    assert [request.url.path for request in jira.asked] == ["/rest/api/3/issue/PAY-1"]


async def test_a_search_the_account_may_not_use_does_not_lose_the_epic(jira):
    """403 is Jira's answer, asking again will not change it: the epic's own text is still worth indexing."""
    jira.children = httpx.Response(403, json={"errorMessages": ["no"]})
    text = await read_epic()
    assert text.startswith("# PAY-1: Refunds\n") and "Epic Child Issues" not in text


@pytest.mark.xfail(strict=True, raises=pytest.fail.Exception, reason=(
    "product bug: _fetch_epic_children turns a 429, a 5xx or a lost connection into 'no children', so the sync "
    "succeeds, chunk_and_index retires the children indexed before and the cases built on them are marked stale"))
@pytest.mark.parametrize("trouble", [httpx.Response(429), httpx.Response(503), httpx.ReadTimeout("slow")],
                         ids=["rate limit", "Jira is down", "timeout"])
async def test_a_child_search_that_can_pass_is_tried_again_like_the_epic_itself(jira, trouble):
    """The same three on the epic's own request raise a retryable error, and the last good text stays."""
    jira.children = trouble
    with pytest.raises(ConnectorFetchError) as failed:
        await read_epic()
    assert failed.value.retryable is True


async def test_nothing_but_a_key_ever_reaches_the_search(jira):
    """The two values go into the JQL: anything else is refused here too, not only by the caller."""
    connector = JiraKnowledgeConnector().with_config(SET_UP)
    with pytest.raises(ConnectorFetchError, match="Not a Jira project key"):
        await connector._fetch_epic_children("PAY-1", 'PAY" OR project = "HR')
    assert await connector._fetch_epic_children('PAY-1" OR project = "HR', "PAY") == ""
    assert jira.asked == []


# ── The connection test on the settings page ─────────────────────────────


@pytest.mark.parametrize(("config", "answer", "result"), [
    (SET_UP, httpx.Response(200, json={"displayName": "Bot"}), (True, None, "Authenticated as Bot")),
    (SET_UP, httpx.Response(200, json={"emailAddress": "b@a.test"}), (True, None, "Authenticated as b@a.test")),
    (SET_UP, httpx.Response(401, text="no" * 200), (False, "HTTP 401", "no" * 100)),
    (SET_UP, httpx.ConnectError("no route"), (False, "no route", None)),
    ({**SET_UP, "api_token": ""}, None, (False, "Jira credentials not configured",
                                         "Set the Jira domain, email and API token under Settings -> Integrations")),
], ids=["works", "works without a name", "refused", "unreachable", "half configured"])
async def test_the_connection_test_says_what_happened(jira, config, answer, result):
    jira.epic = answer

    outcome = await JiraKnowledgeConnector().with_config(config).test_connection()

    assert (outcome["success"], outcome["error"], outcome["detail"]) == result
    assert [request.url.path for request in jira.asked] == ([] if answer is None else ["/rest/api/3/myself"])


@pytest.mark.parametrize(("missing", "said"), [("domain", "no domain"), ("api_token", "credentials not configured"),
                                               ("email", "credentials not configured")])
async def test_an_unfinished_setup_is_named_instead_of_asked(jira, missing, said):
    connector = JiraKnowledgeConnector().with_config({**SET_UP, missing: None})
    with pytest.raises(ConnectorFetchError, match=said):
        await connector.fetch_content("https://acme.jira.test/browse/PAY-1")
    assert jira.asked == []
