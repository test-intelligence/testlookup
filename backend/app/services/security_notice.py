"""A short email to the account's owner when how they sign in changes.

A password change, MFA turned on or off, and a new API key are what someone
who has taken over an account does first. The owner had no way to learn of
one they did not make. Each now sends them a notice, when the deployment has
an SMTP relay and ``SECURITY_NOTICE_EMAILS`` is on.

The notice says what changed and what to do if it was not them. It carries no
link, no token, no address and no key: there is nothing in it to act on for
someone who reads the mailbox, and nothing for a phishing mail to imitate
beyond the words. It is sent after the change is committed, from a background
task, and a relay that is down never fails the request.
"""
from __future__ import annotations

import html
import logging
from typing import Any, Optional

from app.core.config import settings

logger = logging.getLogger("services.security_notice")

#: kind -> (subject, what happened)
NOTICES: dict[str, tuple[str, str]] = {
    "password_changed": (
        "Your TestLookup password was changed",
        "The password of your TestLookup account was changed.",
    ),
    "password_reset": (
        "Your TestLookup password was reset",
        "The password of your TestLookup account was set with a reset link.",
    ),
    "mfa_enabled": (
        "Two-step sign-in was turned on for your TestLookup account",
        "Two-step sign-in (an authenticator code) was turned on for your TestLookup account.",
    ),
    "mfa_disabled": (
        "Two-step sign-in was turned off for your TestLookup account",
        "Two-step sign-in was turned off for your TestLookup account. Signing in now needs the password only.",
    ),
    "api_key_created": (
        "A new API key was created for your TestLookup account",
        "A new API key was created for your TestLookup account. It can act with your access until it is revoked.",
    ),
}

NOT_YOU = (
    "If this was you, there is nothing to do. If it was not, sign in and change your password, "
    "review your API keys and signed-in sessions, and tell your TestLookup administrator."
)


def render(kind: str) -> tuple[str, str, str]:
    """``(subject, html body, text body)`` of a notice. Fixed text only."""
    subject, what = NOTICES[kind]
    body_html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#111827;max-width:560px;">'
        f'<h2 style="font-size:18px;">{html.escape(subject)}</h2>'
        f"<p>{html.escape(what)}</p>"
        f'<p style="font-size:13px;color:#374151;">{html.escape(NOT_YOU)}</p>'
        "</div>"
    )
    return subject, body_html, f"{what}\n\n{NOT_YOU}"


async def send(to_email: Optional[str], kind: str) -> bool:
    """Send one notice. True only when it was handed to the relay. Never raises."""
    if not settings.SECURITY_NOTICE_EMAILS or not to_email or kind not in NOTICES:
        return False
    try:
        from app.services.account_links_service import send_link_email

        subject, body_html, body_text = render(kind)
        return bool(await send_link_email(to_email, subject, body_html, body_text))
    except Exception as exc:  # noqa: BLE001 - a notice never fails the change it reports
        logger.warning("security_notice_failed: kind=%s error=%s", kind, type(exc).__name__)
        return False


def schedule(background_tasks: Any, to_email: Optional[str], kind: str) -> None:
    """Queue a notice for after the response. A route called without a task queue sends none."""
    if background_tasks is None or not to_email:
        return
    background_tasks.add_task(send, to_email, kind)
