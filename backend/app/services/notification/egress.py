"""Where a notification is allowed to be delivered across the egress boundary.

Re-audit finding H10. ``THREAT_MODEL.md`` states that an air-gapped deployment
"will see zero application-level egress" when ``AI_OFFLINE_MODE=true``, and
lists the outbound paths that honour it — LLM inference, GitHub Checks,
outbound webhooks. Slack, Teams and SMTP appear nowhere in that table and
checked nothing: every one of them would happily post a notification containing
failure text, test names and build metadata to a public endpoint on a
deployment whose entire premise is that it does not talk to the internet.

The gate is **residency, not product name**. The same reasoning as re-audit C3:
a destination is remote because of where it resolves, not because of what it is
called. That distinction matters in both directions here —

* a self-hosted, Slack-compatible webhook on the LAN is a legitimate offline
  destination, and blocking it by channel name would break an air-gapped
  deployment's own alerting;
* an SMTP relay at ``smtp.gmail.com`` is egress no matter that "email" sounds
  internal, and an operator who set it has left the box.

So each sender asks whether *this* destination is on-box. Deployment-owned
destinations follow that residency decision; lower-privilege personal and team
webhooks additionally need an operator-approved exact origin before they may
reach a private service.

Refusing raises rather than returning quietly. ``manager.py`` renders the
exception into the delivery's stored status, and that file already draws the
same line for a channel that is not configured: "An unconfigured channel is a
failure, not a send." A notification that was silently dropped but recorded as
delivered is worse than one recorded as blocked, because only the second tells
an operator to go and look.

One explicit exception (code review of H10): ``OFFLINE_NOTIFICATION_ALLOWED_HOSTS``
names hosts an operator has decided may receive notifications although they
are off-box -- a hosted Slack workspace, say -- so keeping the LLM ceiling does
not mean giving up alerting. Anything not named there still has to be on-box.

The exception covers only the deployment's own destinations: the global Slack
and Teams webhooks and the SMTP relay, which an admin configures (second code
review of H10). Slack and Teams put every workspace on the same few hosts, so
naming ``hooks.slack.com`` admits every Slack workspace, not only the
operator's. A webhook a user or team lead typed in therefore cannot use that
host-wide exception; a private receiver must match the separate exact-origin
list at save time and again immediately before delivery.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import urlparse

from app.core.config import settings
from app.services.llm_policy_service import host_is_local

logger = logging.getLogger("services.notification.egress")


class WebhookEgressBlocked(RuntimeError):
    """Raised when a caller-controlled webhook is not safe to contact."""


class OfflineEgressBlocked(WebhookEgressBlocked):
    """Raised when offline mode forbids delivering to this destination."""


@dataclass(frozen=True)
class SafeOutboundFailure:
    """The non-secret fields an outbound delivery failure may expose."""

    channel: str
    exception_type: str
    status_code: int | None
    origin: str
    detail: str


class OutboundDeliveryError(RuntimeError):
    """A transport failure whose text contains no credential-bearing URL."""

    def __init__(self, failure: SafeOutboundFailure):
        self.failure = failure
        super().__init__(failure.detail)


def sanitize_outbound_url(destination: str | None) -> str:
    """Return only an HTTP(S) origin, never URL credentials or resource data.

    Webhook paths and query strings are commonly bearer credentials.  This
    formatter reconstructs the value from parsed scheme, hostname, and port,
    so userinfo, path, parameters, query, and fragment cannot cross a logging
    or persistence boundary.  Invalid values become a fixed placeholder
    rather than falling back to the original text.
    """
    try:
        parsed = urlparse((destination or "").strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except (TypeError, ValueError):
        return "[unavailable]"
    if scheme not in ("http", "https") or not host:
        return "[unavailable]"
    authority = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        authority = f"{authority}:{port}"
    return f"{scheme}://{authority}"


def safe_outbound_failure(
    channel: object, destination: str | None, exc: BaseException
) -> SafeOutboundFailure:
    """Reduce an outbound exception to safe diagnostics and persisted detail."""
    if isinstance(exc, OutboundDeliveryError):
        return exc.failure

    channel_name = str(getattr(channel, "value", channel) or "unknown").lower()
    exception_type = type(exc).__name__
    status = getattr(getattr(exc, "response", None), "status_code", None)
    status_code = status if isinstance(status, int) and not isinstance(status, bool) else None
    origin = sanitize_outbound_url(destination)

    # These messages are authored locally and contain at most a parsed host;
    # callers depend on them to explain offline-policy refusals.  Arbitrary
    # transport exception text is never retained.
    if isinstance(exc, WebhookEgressBlocked):
        detail = str(exc)
    else:
        status_text = str(status_code) if status_code is not None else "unavailable"
        detail = (
            f"{channel_name} delivery failed: exception_type={exception_type} "
            f"status_code={status_text} origin={origin}"
        )
    return SafeOutboundFailure(
        channel=channel_name,
        exception_type=exception_type,
        status_code=status_code,
        origin=origin,
        detail=detail,
    )


def outbound_delivery_error(
    channel: object, destination: str | None, exc: BaseException
) -> OutboundDeliveryError:
    """Wrap a raw transport exception before it leaves the sender boundary."""
    if isinstance(exc, OutboundDeliveryError):
        return exc
    return OutboundDeliveryError(safe_outbound_failure(channel, destination, exc))


def _host_of(destination: str) -> str | None:
    """Hostname from a webhook URL or a bare SMTP host."""
    text = (destination or "").strip()
    if not text:
        return None
    if "://" in text:
        return urlparse(text).hostname
    # A bare host, optionally with a port ("smtp.example.com:587").
    return text.rsplit(":", 1)[0] if text.count(":") == 1 else text


def _webhook_origin(destination: str | None) -> tuple[str, str, int] | None:
    """Return a credential-free HTTP(S) origin for a webhook destination."""
    text = (destination or "").strip()
    try:
        parsed = urlparse(text)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except (TypeError, ValueError):
        return None
    if (
        scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or any(character.isspace() for character in text)
    ):
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def _configured_private_webhook_origins() -> frozenset[tuple[str, str, int]]:
    """Parse the operator's private webhook list as exact origins only."""
    origins: set[tuple[str, str, int]] = set()
    for entry in (settings.WEBHOOK_PRIVATE_ALLOWED_ORIGINS or "").split(","):
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            parsed = urlparse(candidate)
        except (TypeError, ValueError):
            continue
        origin = _webhook_origin(candidate)
        if (
            origin is None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            continue
        origins.add(origin)
    return frozenset(origins)


def private_webhook_origin_listed(destination: str | None) -> bool:
    """Whether the operator allowed this webhook's exact scheme, host and port."""
    origin = _webhook_origin(destination)
    return origin is not None and origin in _configured_private_webhook_origins()


def _assert_user_webhook_configurable(channel: str, destination: str | None) -> tuple[str, bool]:
    """Validate a user/team webhook and require approval when it is private."""
    origin = _webhook_origin(destination)
    if origin is None:
        raise WebhookEgressBlocked(
            f"The {channel} webhook must be an http or https URL without "
            "userinfo, whitespace, or a fragment"
        )
    _scheme, host, _port = origin
    local = host_is_local(host)
    if local and not private_webhook_origin_listed(destination):
        raise WebhookEgressBlocked(
            f"The {channel} webhook origin is private and is not in "
            "WEBHOOK_PRIVATE_ALLOWED_ORIGINS; an administrator must list its "
            "exact scheme, host, and port"
        )
    return host, local


def _deployment_webhook_host(channel: str, destination: str | None) -> str:
    """Validate a global webhook without reflecting its configured value."""
    origin = _webhook_origin(destination)
    if origin is None:
        raise WebhookEgressBlocked(
            f"The deployment-wide {channel} webhook setting is invalid; configure "
            "an http or https URL without userinfo, whitespace, or a fragment"
        )
    _scheme, host, _port = origin
    return host


async def assert_user_webhook_configurable_async(
    channel: str, destination: str | None
) -> None:
    """Apply the private-origin rule before a personal or team webhook is saved."""
    await asyncio.to_thread(_assert_user_webhook_configurable, channel, destination)


def assert_delivery_allowed(
    channel: str, destination: str | None, *, deployment_wide: bool = False
) -> None:
    """Enforce exact private origins and the ``AI_OFFLINE_MODE`` ceiling.

    Fails CLOSED: a destination that cannot be resolved, or that resolves to
    even one routable address, is treated as remote. Under an offline ceiling
    "we could not prove this stays on-box" must deny.

    ``deployment_wide=True`` marks the deployment's own destination (a global
    webhook, the SMTP relay), the only kind ``OFFLINE_NOTIFICATION_ALLOWED_HOSTS``
    can admit, and the only kind admitted on residency alone. Every webhook
    destination must use a valid HTTP(S) URL; a personal or team webhook must
    also match an exact private origin named in ``WEBHOOK_PRIVATE_ALLOWED_ORIGINS``.
    """
    webhook = channel.lower() in {"slack", "teams"}
    host: str | None
    local = False
    if webhook and deployment_wide:
        try:
            host = _deployment_webhook_host(channel, destination)
        except WebhookEgressBlocked as exc:
            if settings.AI_OFFLINE_MODE:
                raise OfflineEgressBlocked(str(exc)) from exc
            raise
    elif webhook:
        try:
            host, local = _assert_user_webhook_configurable(channel, destination)
        except WebhookEgressBlocked as exc:
            if settings.AI_OFFLINE_MODE:
                raise OfflineEgressBlocked(str(exc)) from exc
            raise
    else:
        host = _host_of(destination or "")

    if not settings.AI_OFFLINE_MODE:
        return

    if not host:
        # Nothing to check means nothing to trust.
        raise OfflineEgressBlocked(
            f"AI_OFFLINE_MODE=true and the {channel} destination is unset — "
            "refusing to deliver"
        )

    listed = _allow_listed(host)
    if listed and deployment_wide:
        return

    if local or host_is_local(host):
        if deployment_wide or private_webhook_origin_listed(destination):
            return
        # On-box is not the same as safe to reach. A webhook a user or a team
        # typed in is theirs to aim: admitted on residency alone, it let any
        # signed-in user make this server POST to loopback and the private
        # network (the fence that refuses those addresses exists only online).
        # Offline, such a webhook may reach a private host only when the
        # operator named it, the rule the online path already applies.
        logger.warning(
            "offline_private_webhook_blocked channel=%s host=%s", channel, host
        )
        raise OfflineEgressBlocked(
            f"AI_OFFLINE_MODE=true and the {channel} destination '{host}' is a "
            "loopback or private address that is not in "
            "WEBHOOK_PRIVATE_ALLOWED_ORIGINS — a webhook set per user or per team "
            "may reach a private service only when an administrator has listed "
            "its exact scheme, host, and port"
        )

    logger.warning(
        "offline_egress_blocked channel=%s host=%s deployment_wide=%s",
        channel, host, deployment_wide,
    )
    message = (
        f"AI_OFFLINE_MODE=true but the {channel} destination '{host}' is not a "
        "loopback or private address — refusing to send notification content "
        "off-box"
    )
    if listed:
        # Say why the operator's exception did not apply; a refusal of a host
        # they named would otherwise read as a bug.
        message += (
            f"; OFFLINE_NOTIFICATION_ALLOWED_HOSTS names '{host}', but it covers "
            "only the deployment's own webhooks and mail relay, not a webhook "
            "set per user or per team"
        )
    raise OfflineEgressBlocked(message)


def _allow_listed(host: str) -> bool:
    """Whether an operator named this off-box host as an allowed destination.

    ``OFFLINE_NOTIFICATION_ALLOWED_HOSTS`` is comma-separated. ``hooks.slack.com``
    matches that host only; ``.example.com`` matches any subdomain of
    example.com, on a dot boundary, and not example.com itself. Consulted for a
    deployment-wide destination only (see :func:`assert_delivery_allowed`).
    """
    entries = [
        entry.strip().lower()
        for entry in (settings.OFFLINE_NOTIFICATION_ALLOWED_HOSTS or "").split(",")
        if entry.strip()
    ]
    name = host.strip().lower().rstrip(".")
    for entry in entries:
        if entry.startswith("."):
            if name.endswith(entry):
                return True
        elif name == entry:
            return True
    return False


def _domain_listed(domain: str, entries: list[str]) -> bool:
    name = domain.strip().lower().rstrip(".")
    for entry in entries:
        if entry.startswith("."):
            if name.endswith(entry):
                return True
        elif name == entry:
            return True
    return False


def assert_recipients_allowed(relay: str | None, recipients: str | list[str] | None) -> None:
    """Refuse mail to recipients offline mode does not admit (re-audit N25).

    The relay gate above judges where the connection goes. Mail then goes
    wherever the addresses point, and a relay the operator allow-listed
    because it is hosted (``smtp.office365.com``) delivers to any mailbox on
    the internet -- including an address a user typed into their own
    notification preferences. Offline mode admitted that relay to reach the
    organisation's own people, not everyone.

    The rule, when ``AI_OFFLINE_MODE`` is on:

    * ``OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS`` set: every recipient's
      domain must match it (``corp.example`` exactly, ``.corp.example`` any
      subdomain), whatever the relay. The operator's own list is the fence.
    * unset, and the relay is off-box (so it was admitted only through the
      allow-list): refused. An operator who makes a hosted relay the offline
      exception must say where its mail may go.
    * unset, and the relay is on-box: allowed. That relay is the
      organisation's own mail system and its onward routing is that MTA's
      policy, which is where an air-gapped site already controls it.
    """
    if not settings.AI_OFFLINE_MODE:
        return
    from email.utils import getaddresses

    raw = [recipients] if isinstance(recipients, str) else list(recipients or [])
    addresses = [address for _name, address in getaddresses(raw) if address]
    if not addresses:
        raise OfflineEgressBlocked(
            "AI_OFFLINE_MODE=true and the email has no recipient -- refusing to deliver"
        )
    entries = [
        entry.strip().lower()
        for entry in (settings.OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS or "").split(",")
        if entry.strip()
    ]
    if not entries:
        host = _host_of(relay or "")
        if host and host_is_local(host):
            return
        raise OfflineEgressBlocked(
            f"AI_OFFLINE_MODE=true and the SMTP relay '{host}' is off-box: set "
            "OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS to the domains its mail may reach"
        )
    for address in addresses:
        _local, at, domain = address.rpartition("@")
        if not at or not _domain_listed(domain, entries):
            logger.warning("offline_email_recipient_blocked domain=%s", domain or "?")
            raise OfflineEgressBlocked(
                f"AI_OFFLINE_MODE=true and the recipient domain '{domain or address}' is not "
                "in OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS -- refusing to deliver"
            )


async def assert_recipients_allowed_async(
    relay: str | None, recipients: str | list[str] | None
) -> None:
    """:func:`assert_recipients_allowed` with the relay's residency lookup off the loop."""
    if not settings.AI_OFFLINE_MODE:
        return
    await asyncio.to_thread(assert_recipients_allowed, relay, recipients)


def delivery_http_client(destination: str | None, *, deployment_wide: bool = False):
    """The HTTP client a webhook send must use once the gate has passed.

    Re-audit N8. Offline, a webhook is admitted because its host resolved
    on-box -- and it was then posted through the PUBLIC-only client, which
    resolved the name again and would connect to whatever public address it
    answered this time (and refused the on-box one the gate approved). Every
    offline destination that was admitted by residency now goes through a
    client that re-validates and pins the on-box address at connect time.

    Only the operator's allow-listed deployment-wide host (e.g. a hosted Slack
    workspace in ``OFFLINE_NOTIFICATION_ALLOWED_HOSTS``) is off-box by design,
    and keeps the public client. Online, the public client is the default.
    An exact origin in ``WEBHOOK_PRIVATE_ALLOWED_ORIGINS`` uses the pinned
    local-only client, which checks and pins its peer at connection time.
    """
    from app.core.http_client import get_public_http_client
    from app.services.llm_egress import get_local_only_http_client

    host = _host_of(destination or "")
    if settings.AI_OFFLINE_MODE:
        if not (host and deployment_wide and _allow_listed(host)):
            return get_local_only_http_client()
    elif private_webhook_origin_listed(destination):
        return get_local_only_http_client()
    return get_public_http_client()


async def assert_delivery_allowed_async(
    channel: str, destination: str | None, *, deployment_wide: bool = False
) -> None:
    """:func:`assert_delivery_allowed`, with the DNS lookup off the event loop.

    The residency check resolves the host with a blocking ``getaddrinfo``, and
    a public host's answer is cached for 30 s only, so a burst of sends would
    re-resolve on the loop that also serves requests (code review of H10; the
    same class as N11).
    """
    await asyncio.to_thread(
        assert_delivery_allowed, channel, destination, deployment_wide=deployment_wide
    )


async def _configured_destinations() -> list[tuple[str, str | None]]:
    """The deployment-wide Slack, Teams and SMTP destinations, as sends see them.

    Webhooks come from the resolver the probes use (encrypted settings, then
    legacy inline values, then the environment); SMTP from the configuration
    the email senders use. Per-user webhooks are judged when they are used.
    """
    from app.db.postgres import AsyncSessionLocal
    from app.services.integration_config_service import resolve_global_notification_webhooks
    from app.services.notification.email_service import _get_smtp_cfg, smtp_host

    try:
        async with AsyncSessionLocal() as db:
            hooks = await resolve_global_notification_webhooks(db)
    except Exception:  # noqa: BLE001 -- fall back to what the environment says
        hooks = {
            "slack_enabled": settings.SLACK_ENABLED,
            "slack_webhook_url": settings.SLACK_WEBHOOK_URL,
            "teams_enabled": settings.TEAMS_ENABLED,
            "teams_webhook_url": settings.TEAMS_WEBHOOK_URL,
        }
    destinations: list[tuple[str, str | None]] = []
    if hooks.get("slack_enabled") and hooks.get("slack_webhook_url"):
        destinations.append(("Slack", hooks["slack_webhook_url"]))
    if hooks.get("teams_enabled") and hooks.get("teams_webhook_url"):
        destinations.append(("Teams", hooks["teams_webhook_url"]))
    smtp_cfg = await _get_smtp_cfg()
    if smtp_cfg.get("enabled"):
        destinations.append(("SMTP", smtp_host(smtp_cfg)))
    return destinations


#: Stored personal webhooks looked at per start-up. Each needs a name lookup,
#: so the check is bounded; the message says when it stopped early.
PERSONAL_WEBHOOK_CHECK_LIMIT = 500


async def _refused_personal_webhooks() -> tuple[int, int, bool]:
    """``(checked, refused, more)`` over the webhooks people saved on their own preferences.

    These are judged when they are used, which is too late to tell anyone: the
    person's notifications stop arriving and the only trace is a refused
    delivery in the log. Counting them at start-up says so once, up front.
    Nothing is logged about any one webhook, only the totals.
    """
    from sqlalchemy import or_, select

    from app.db.postgres import AsyncSessionLocal
    from app.models.postgres import NotificationPreference
    from app.services import notification_webhook_secret

    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(NotificationPreference.slack_webhook_url, NotificationPreference.teams_webhook_url)
                .where(or_(
                    NotificationPreference.slack_webhook_url.is_not(None),
                    NotificationPreference.teams_webhook_url.is_not(None),
                ))
                .limit(PERSONAL_WEBHOOK_CHECK_LIMIT + 1)
            )
        ).all()
    more = len(rows) > PERSONAL_WEBHOOK_CHECK_LIMIT
    checked = refused = 0
    for slack, teams in rows[:PERSONAL_WEBHOOK_CHECK_LIMIT]:
        for channel, stored in (("Slack", slack), ("Teams", teams)):
            if not stored:
                continue
            checked += 1
            try:
                url = notification_webhook_secret.unseal(stored)
                await assert_delivery_allowed_async(channel, url, deployment_wide=False)
            except OfflineEgressBlocked:
                refused += 1
            except Exception:  # noqa: BLE001 -- a value that cannot be read will not be delivered either
                refused += 1
    return checked, refused, more


async def offline_destination_warnings() -> list[str]:
    """One message per configured destination offline mode will refuse.

    Called at API startup (code review of H10), so an operator learns that the
    Slack webhook or the mail relay is refused from the startup log, not from
    the first notification that never arrives.
    """
    if not settings.AI_OFFLINE_MODE:
        return []
    warnings: list[str] = []
    for channel, destination in await _configured_destinations():
        try:
            # Every destination listed is the deployment's own.
            await assert_delivery_allowed_async(channel, destination, deployment_wide=True)
        except OfflineEgressBlocked as exc:
            warnings.append(str(exc))
    try:
        checked, refused, more = await _refused_personal_webhooks()
    except Exception:  # noqa: BLE001 -- the count is a courtesy; the deployment-wide warnings stand
        return warnings
    if refused:
        scope = f"the first {checked}" if more else f"{checked}"
        warnings.append(
            f"AI_OFFLINE_MODE=true: {refused} of {scope} personal Slack/Teams webhooks saved in "
            "notification preferences will be refused when used. A personal webhook is delivered "
            "offline only to an on-box origin named in WEBHOOK_PRIVATE_ALLOWED_ORIGINS; list the "
            "exact scheme, host, and port there, or ask the owners to remove the webhook."
        )
    return warnings
