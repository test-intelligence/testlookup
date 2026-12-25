"""``/api/v1/chat``: a person's own conversations about one project's results.

A conversation belongs to the person who started it and to one project they can open now: nobody else reads, writes or
deletes it, and leaving the project closes it. It may be pinned to one published report. The first question names it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.agents.conversation import ChatTurnError, ConversationAgent
from app.db import mongo
from app.models.postgres import ChatMessage, ChatSession, ProjectMember, TestRun as RunRow, UserRole
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

SESSIONS = "/api/v1/chat/sessions"
START = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(ChatSession, ChatMessage, RunRow) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    project, other = await make_project(sessions), await make_project(sessions)
    return SimpleNamespace(
        project=project, other=other, dana=await make_user(sessions, UserRole.VIEWER, project, other),
        teammate=await make_user(sessions, UserRole.QA_LEAD, project), admin=await make_user(sessions, UserRole.ADMIN))


async def _chat(sessions, owner, project, title="New conversation", minutes=0, **values):
    at = START + timedelta(minutes=minutes)
    return await save(sessions, ChatSession(**{
        "id": uuid.uuid4(), "user_id": owner.id, "project_id": project.id if project else None, "title": title,
        "created_at": at, "updated_at": at, **values}))


async def _stored(sessions, model=ChatSession):
    async with sessions() as db:
        return (await db.scalars(select(model))).all()


# -- starting a conversation -------------------------------------------------------------------------------------


async def test_a_member_starts_a_conversation_about_their_project(client, sessions, team):
    created = await client.post(SESSIONS, json={"project_id": str(team.project.id)}, headers=auth(team.dana))

    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["project_id"], body["title"], body["active_report_id"]) == (
        str(team.project.id), "New conversation", None)
    [stored] = await _stored(sessions)
    assert (str(stored.id), stored.user_id, stored.project_id) == (body["id"], team.dana.id, team.project.id)


@pytest.fixture
def published(monkeypatch):
    """The document store holds version 3 of one published report."""
    report = {"report_id": "r-1", "report_version": 3, "status": "published"}

    class _Reports:
        async def find_one(self, query, _projection):
            return report if all(report.get(key) == value for key, value in query.items()) else None

    monkeypatch.setattr(mongo, "get_mongo_db", lambda: {mongo.Collections.DECISION_REPORTS: _Reports()})
    return report


async def test_a_conversation_can_be_pinned_to_the_published_version_of_a_report(client, sessions, team, published):
    run = await save(sessions, RunRow(id=uuid.uuid4(), project_id=team.project.id, build_number="7", status="FAILED"))
    published.update(project_id=str(team.project.id), test_run_id=str(run.id))
    asked = {"project_id": str(team.project.id), "active_test_run_id": str(run.id), "active_report_id": "r-1"}

    pinned = await client.post(SESSIONS, json=asked, headers=auth(team.dana))

    assert (pinned.status_code, pinned.json()["active_report_version"]) == (201, 3), pinned.text
    for change, reason in (
        ({"active_report_version": 2}, "Published DecisionReport version not found"),
        ({"active_test_run_id": str(uuid.uuid4())}, "Test run not found in the selected project"),
        ({"project_id": str(team.other.id)}, "Test run not found in the selected project"),
        ({"active_test_run_id": None}, "project_id, active_test_run_id, and active_report_id are required"),
    ):
        refused = await client.post(SESSIONS, json={**asked, **change}, headers=auth(team.dana))
        assert refused.status_code == 422 and refused.json()["detail"].startswith(reason)
    published["status"] = "draft"
    unpublished = await client.post(SESSIONS, json=asked, headers=auth(team.dana))
    assert (unpublished.status_code, unpublished.json()["detail"]) == (422, "Published DecisionReport version not found")
    assert len(await _stored(sessions)) == 1


async def test_a_conversation_needs_a_project_the_person_can_open(client, sessions, team):
    refused = await client.post(SESSIONS, json={"project_id": str(team.other.id)}, headers=auth(team.teammate))
    nowhere = await client.post(SESSIONS, json={}, headers=auth(team.teammate))
    assert (refused.status_code, nowhere.status_code) == (403, 422)
    assert await _stored(sessions) == []


# -- reading and deleting ----------------------------------------------------------------------------------------


async def test_a_person_sees_their_own_conversations_newest_first_while_they_can_open_the_project(client, sessions, team):
    await _chat(sessions, team.dana, team.project, "older")
    await _chat(sessions, team.dana, team.project, "newer", minutes=5)
    await _chat(sessions, team.dana, team.other, "elsewhere", minutes=9)
    await _chat(sessions, team.dana, None, "no project", minutes=9)
    await _chat(sessions, team.teammate, team.project, "the teammate's")

    async def _titles(who, **params):
        return [row["title"] for row in (await client.get(SESSIONS, params=params, headers=auth(who))).json()]

    assert await _titles(team.dana) == ["elsewhere", "newer", "older"]
    assert await _titles(team.dana, project_id=str(team.project.id)) == ["newer", "older"]
    assert await _titles(team.admin) == []
    async with sessions() as db:
        await db.execute(delete(ProjectMember).where(
            ProjectMember.user_id == team.dana.id, ProjectMember.project_id == team.other.id))
        await db.commit()
    assert await _titles(team.dana) == ["newer", "older"]


async def test_the_latest_messages_are_read_oldest_first(client, sessions, team):
    chat = await _chat(sessions, team.dana, team.project)
    said = [("user", "q1"), ("assistant", "a1"), ("summary", "compressed"), ("user", "q2"), ("assistant", "a2")]
    await save(sessions, *[
        ChatMessage(id=uuid.uuid4(), session_id=chat.id, role=role, content=text, created_at=START + timedelta(minutes=n))
        for n, (role, text) in enumerate(said)])
    url = f"{SESSIONS}/{chat.id}/messages"

    async def _read(**params):
        return await client.get(url, params=params, headers=auth(team.dana))

    assert [m["content"] for m in (await _read()).json()] == ["q1", "a1", "q2", "a2"]
    assert [m["content"] for m in (await _read(limit=3)).json()] == ["a1", "q2", "a2"]
    assert [(await _read(limit=limit)).status_code for limit in (0, 1, 200, 201)] == [422, 200, 200, 422]
    assert (await client.get(url, headers=auth(team.teammate))).status_code == 403


async def test_only_its_owner_deletes_a_conversation(client, sessions, team):
    chat, kept = await _chat(sessions, team.dana, team.project), await _chat(sessions, team.dana, team.project)
    url = f"{SESSIONS}/{chat.id}"
    refused = await client.delete(url, headers=auth(team.teammate))
    assert refused.status_code == 403 and len(await _stored(sessions)) == 2

    gone = await client.delete(url, headers=auth(team.dana))

    assert (gone.status_code, gone.content) == (204, b"")
    assert [row.id for row in await _stored(sessions)] == [kept.id]
    assert (await client.delete(url, headers=auth(team.dana))).status_code == 404
    assert (await client.delete(f"{SESSIONS}/latest", headers=auth(team.dana))).status_code == 400


# -- asking a question ---------------------------------------------------------------------------------------------


@pytest.fixture
def assistant(monkeypatch):
    """The model replaced: it records what it was asked and answers, or fails the way ``failure`` says."""
    world = SimpleNamespace(asked=[], failure=None)

    async def _answer(_self, **turn):
        world.asked.append(turn)
        if world.failure:
            raise world.failure
        return {"reply": "Two tests failed.", "sources": [{"type": "test_run", "id": "7"}],
                "tool_trace": [{"tool": "runs", "summary": "read one run"}]}

    monkeypatch.setattr(ConversationAgent, "chat", _answer)
    return world


async def test_the_first_question_is_answered_and_names_the_conversation(client, sessions, team, assistant):
    chat = await _chat(sessions, team.dana, team.project, active_report_id="r-1", active_report_version=3)
    url = f"{SESSIONS}/{chat.id}/messages"
    question = "  Why did the nightly run fail?" + " Tell me more." * 10

    answer = await client.post(url, json={"message": question}, headers=auth(team.dana))

    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "session_id": str(chat.id), "reply": "Two tests failed.", "sources": [{"type": "test_run", "id": "7"}],
        "tool_trace": [{"tool": "runs", "summary": "read one run"}], "suggested_actions": []}
    [asked] = assistant.asked
    assert (asked["project_id"], asked["user_id"], asked["report_id"], asked["report_version"]) == (
        str(team.project.id), str(team.dana.id), "r-1", 3)
    assert [row.title for row in await _stored(sessions)] == [question.strip()[:80]]

    await client.post(url, json={"message": "And the run before?"}, headers=auth(team.dana))
    assert [row.title for row in await _stored(sessions)] == [question.strip()[:80]]


@pytest.mark.parametrize(("code", "status"), [("budget_exceeded", 429), ("timeout", 504), ("provider_down", 503)])
async def test_a_question_without_an_answer_says_why_and_still_names_the_conversation(
    client, sessions, team, assistant, code, status,
):
    chat = await _chat(sessions, team.dana, team.project)
    assistant.failure = ChatTurnError(code, "No answer this time.", retryable=True, detail="host db-7 refused")

    answer = await client.post(f"{SESSIONS}/{chat.id}/messages", json={"message": "Why?"}, headers=auth(team.dana))

    assert (answer.status_code, answer.json()["detail"]) == (
        status, {"code": code, "message": "No answer this time.", "retryable": True})
    assert [row.title for row in await _stored(sessions)] == ["Why?"]


async def test_a_question_stays_in_the_conversations_project(client, sessions, team, assistant):
    chat, loose = await _chat(sessions, team.dana, team.project), await _chat(sessions, team.teammate, None)

    async def _ask(row, who, project):
        body = {"message": "Why?", **({"project_id": str(project.id)} if project else {})}
        return await client.post(f"{SESSIONS}/{row.id}/messages", json=body, headers=auth(who))

    moved = await _ask(chat, team.dana, team.other)
    assert (moved.status_code, moved.json()["detail"]) == (422, "message project_id must match the session project")
    assert (await _ask(chat, team.teammate, None)).status_code == 403  # somebody else's conversation
    assert (await _ask(loose, team.teammate, None)).status_code == 422  # no project at all
    assert (await _ask(loose, team.teammate, team.other)).status_code == 403  # a project they cannot open
    assert assistant.asked == [] and {row.title for row in await _stored(sessions)} == {"New conversation"}
    assert (await _ask(chat, team.dana, team.project)).status_code == 200
    assert (await _ask(loose, team.teammate, team.project)).status_code == 200
    assert [turn["project_id"] for turn in assistant.asked] == [str(team.project.id)] * 2
