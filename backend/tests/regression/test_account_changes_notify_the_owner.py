"""The owner of an account is told when how they sign in changes.

A password change, MFA turned on or off and a new API key are what someone who
has taken over an account does first, and the owner had no way to learn of one
they did not make.
"""
from __future__ import annotations

import inspect

import pytest
from fastapi import BackgroundTasks

from app.core.config import settings
from app.routers import api_keys, auth, mfa
from app.services import account_links_service, security_notice


@pytest.fixture
def outbox(monkeypatch):
    sent: list[tuple[str, str, str, str]] = []

    async def _send(to_email, subject, html_body, text_body):
        sent.append((to_email, subject, html_body, text_body))
        return True

    monkeypatch.setattr(account_links_service, "send_link_email", _send)
    monkeypatch.setattr(settings, "SECURITY_NOTICE_EMAILS", True)
    return sent


@pytest.mark.parametrize("kind", sorted(security_notice.NOTICES))
async def test_each_notice_says_what_changed_and_carries_nothing_to_act_on(outbox, kind):
    assert await security_notice.send("ada@example.test", kind) is True
    (to_email, subject, html_body, text_body) = outbox[0]
    assert to_email == "ada@example.test" and subject == security_notice.NOTICES[kind][0]
    assert security_notice.NOT_YOU in text_body
    for body in (html_body, text_body):
        assert "http" not in body and "href" not in body, "no link: nothing for a phishing mail to imitate"
        assert "ada@example.test" not in body and "qai_" not in body


async def test_turned_off_or_without_an_address_nothing_is_sent(outbox, monkeypatch):
    assert await security_notice.send(None, "password_changed") is False
    assert await security_notice.send("ada@example.test", "not-a-kind") is False
    monkeypatch.setattr(settings, "SECURITY_NOTICE_EMAILS", False)
    assert await security_notice.send("ada@example.test", "password_changed") is False
    assert outbox == []


async def test_a_relay_that_fails_never_fails_the_change(monkeypatch):
    async def _boom(*_args):
        raise RuntimeError("relay down")

    monkeypatch.setattr(account_links_service, "send_link_email", _boom)
    monkeypatch.setattr(settings, "SECURITY_NOTICE_EMAILS", True)
    assert await security_notice.send("ada@example.test", "mfa_disabled") is False


async def test_a_notice_is_queued_for_after_the_response_and_then_sent(outbox):
    tasks = BackgroundTasks()
    security_notice.schedule(tasks, "ada@example.test", "api_key_created")
    assert outbox == [], "nothing is sent while the request is being answered"
    await tasks()
    assert [entry[1] for entry in outbox] == [security_notice.NOTICES["api_key_created"][0]]

    security_notice.schedule(None, "ada@example.test", "api_key_created")  # a direct call: no queue, no notice
    security_notice.schedule(BackgroundTasks(), None, "api_key_created")
    assert len(outbox) == 1


@pytest.mark.parametrize("route,kind", [
    (auth.change_password, "password_changed"),
    (auth.reset_password, "password_reset"),
    (mfa.confirm_enrollment, "mfa_enabled"),
    (mfa.disable_mfa, "mfa_disabled"),
    (api_keys.create_api_key, "api_key_created"),
])
def test_each_route_queues_its_notice_after_its_commit(route, kind):
    source = inspect.getsource(route)
    notice = source.index(f'security_notice.schedule(background_tasks, owner_email, "{kind}")')
    assert source.rindex("await db.commit()", 0, notice) > 0, "queued only once the change is committed"
    assert inspect.signature(route).parameters["background_tasks"].annotation in (BackgroundTasks, "BackgroundTasks")


def test_a_key_minted_by_another_key_sends_no_notice():
    """A pipeline rotating its own key is not the owner's account changing hands."""
    source = inspect.getsource(api_keys.create_api_key)
    at = source.index('"api_key_created"')
    assert "if grant is None:" in source[at - 200:at]


def test_the_task_queue_is_not_a_request_parameter():
    """FastAPI supplies the queue itself: it must not appear in the API as an input."""
    from app.main import app

    assert "background_tasks" not in str(app.openapi())
