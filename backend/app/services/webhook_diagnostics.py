"""Webhook delivery diagnostics safe to include in project-visible status and notifications."""
import re
from typing import Any


REENABLE_HINT = "Fix the receiver, then Re-enable it in Admin → Integrations → Outbound webhooks."
_BLOCKED = "The outbound URL policy blocked the receiver."
_SIGNING_FAILED = "The configured signing secret is unavailable."


def public_failure_reason(error: object) -> str | None:
    if error is None or error == "":
        return None
    if not isinstance(error, str):
        return "Webhook delivery failed."
    # Webhook delivery writes "HTTP <status>: <response preview>". A receiver
    # can echo its credential in that preview or in a transport exception.
    status = re.match(r"HTTP ([1-5][0-9]{2})(?::|$)", error)
    if status:
        return f"HTTP {status[1]}"
    if error.startswith("blocked unsafe target URL:") or error == _BLOCKED:
        return _BLOCKED
    if error in ("configured signing secret unavailable", _SIGNING_FAILED):
        return _SIGNING_FAILED
    return "Webhook delivery failed."


def public_activity_context(event_type: str, context: Any) -> Any:
    if event_type == "webhook.circuit_opened" and isinstance(context, dict) and "error" in context:
        return {**context, "error": public_failure_reason(context["error"])}
    return context


def paused_notification_body(error_or_body: str | None) -> str:
    # Existing outbox and history rows contain the raw error followed by this hint.
    reason = public_failure_reason((error_or_body or "").removesuffix(REENABLE_HINT).strip())
    return f"{reason}\n\n{REENABLE_HINT}" if reason else REENABLE_HINT
