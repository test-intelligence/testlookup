"""Tool: check_release_readiness.

The verdict is the server's. ``GET /api/v1/metrics/summary`` already decides
GREEN / AMBER / RED from the project's active release-gate policy (pass-rate
bands plus hard caps) and says which hard caps fired; ``GET
/api/v1/releases/{id}/gate`` returns a release's stored GO / NO_GO /
NOT_EVALUATED decision with its blocking reasons. This tool renders those. It
used to apply its own literal thresholds to KPI values it read from a key the
API does not send, so every pass rate read 0% and every answer was a blocker.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

import httpx
from mcp_types import CallToolResult, TextContent
from typing_extensions import NotRequired, TypedDict

import client as api  # type: ignore[import]
import release_resolver  # type: ignore[import]
import untrusted  # type: ignore[import]
import write_approval  # type: ignore[import]
from tools.metrics import (  # type: ignore[import]
    DEFAULT_WINDOW_DAYS,
    PENDING_TEXT,
    SUMMARY_KPIS,
    describe_downgrade,
    kpi_value,
    readiness_of,
)

_GATE_ICON = {"GO": "🟢", "CONDITIONAL_GO": "🟡", "NO_GO": "🔴", "NOT_EVALUATED": "⚪"}
#: The project signal's icons (the same as ``tools.metrics``'s heading uses).
_READINESS_ICON = {"GREEN": "🟢", "AMBER": "🟡", "RED": "🔴"}


def _never_evaluated(response: httpx.Response) -> bool:
    """Whether a gate 404 is "this release has no stored verdict", not "no such release"."""
    try:
        detail = response.json().get("detail")
    except Exception:  # noqa: BLE001 - a body that is not JSON is not that answer
        return False
    return isinstance(detail, str) and "not been evaluated" in detail.lower()


def _reason_text(reason: Any) -> str:
    if isinstance(reason, dict):
        for key in ("reason", "message", "detail", "text"):
            if isinstance(reason.get(key), str):
                return reason[key]
    return str(reason)


class ProjectPulse(TypedDict):
    state: Literal["available", "pending", "unavailable"]
    days: int
    signal: str | None
    band: NotRequired[str | None]
    downgrades: NotRequired[list[str]]


class ReleaseDecision(TypedDict):
    state: Literal["evaluated", "unevaluated", "unavailable", "stale"]
    release_id: str
    verdict: Literal["GO", "NO_GO", "NOT_EVALUATED"] | None
    decision_id: str | None
    policy_id: str | None
    decided_at: str | None
    reason: str
    reasons: list[str]
    blocking_total: int
    name: NotRequired[str]


class ReleaseReadiness(TypedDict):
    result: str
    project_id: str
    project_pulse: ProjectPulse | None
    release_decisions: list[ReleaseDecision]
    release_lookup: Literal["available", "unavailable"]
    max_age_hours: int | None
    content_notice: str


def _reply(text: str, project_id: str, pulse: dict | None, decisions: list[dict], status: str,
           max_age_hours: int | None) -> CallToolResult:
    # Keep the legacy markdown "result" alongside the new machine-readable fields.
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content={
            "result": text, "project_id": project_id, "project_pulse": pulse,
            "release_decisions": decisions, "release_lookup": status,
            "max_age_hours": max_age_hours, "content_notice": untrusted.DATA_NOTICE,
        },
    )


def _decision(release_id: str, gate: dict | None, max_age_hours: int | None) -> dict:
    result = {
        "release_id": release_id, "state": "unevaluated", "verdict": None,
        "decision_id": None, "policy_id": None, "decided_at": None,
        "reason": "No stored decision", "reasons": [], "blocking_total": 0,
    }
    if gate is None:
        return result
    verdict = gate.get("verdict")
    timestamp = gate.get("decided_at")
    reasons = [_reason_text(r) for r in gate.get("blocking_reasons_display") or gate.get("blocking_reasons") or []]
    total = gate.get("blocking_total")
    result.update(decision_id=gate.get("decision_id"), policy_id=gate.get("policy_id"),
                  decided_at=timestamp, reasons=reasons,
                  blocking_total=total if isinstance(total, int) else len(reasons))
    if verdict not in {"GO", "NO_GO", "NOT_EVALUATED"}:
        return {**result, "state": "unavailable", "reason": "Unrecognized stored decision"}
    try:
        decided = datetime.fromisoformat(timestamp)
        if decided.tzinfo is None:
            decided = decided.replace(tzinfo=timezone.utc)  # Legacy backend UTC.
    except (TypeError, ValueError):
        return {**result, "state": "unavailable", "reason": "Unknown decision time"}
    now = datetime.now(timezone.utc)
    if decided > now:
        return {**result, "state": "unavailable", "reason": "Decision time is in the future"}
    if max_age_hours is not None and decided < now - timedelta(hours=max_age_hours):
        return {**result, "state": "stale", "reason": "Decision exceeds the requested age limit"}
    card = gate.get("scorecard") or gate
    return {**result, "state": "evaluated", "verdict": verdict,
            "reason": card.get("insufficient_reason") or (reasons[0] if reasons else "Stored release decision")}


def _failed_decision(release_id: str, reason: str) -> dict:
    return {**_decision(release_id, None, None), "state": "unavailable", "reason": reason}


def _read_error(exc: httpx.HTTPError) -> str:
    return api.brief_error(exc)


async def _release_gate(project_id: str, release_id: str, max_age_hours: int | None) -> CallToolResult:
    gate = None
    try:
        release_id = str(uuid.UUID(release_id.strip()))
    except ValueError:
        decision = _failed_decision(release_id, "The supplied id is not a release UUID.")
    else:
        try:
            gate = await api.get(api.path("/api/v1/releases/{release_id}/gate", release_id=release_id),
                                 params={"project_id": project_id})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404 and _never_evaluated(exc.response):
                decision = _decision(release_id, None, max_age_hours)
            else:
                detail = "Release was not found (or you cannot read it)." if exc.response.status_code == 404 else _read_error(exc)
                decision = _failed_decision(release_id, detail)
        except httpx.RequestError as exc:
            decision = _failed_decision(release_id, _read_error(exc))
        else:
            if (isinstance(gate, dict) and gate.get("release_id") == release_id
                    and str(gate.get("project_id")).lower() == project_id.lower()):
                decision = _decision(release_id, gate, max_age_hours)
            else:
                decision = _failed_decision(release_id, "The stored decision did not confirm the requested release and project.")

    verdict = decision["verdict"]
    heading = verdict or ("never evaluated" if decision["state"] == "unevaluated" else decision["state"])
    lines = [f"## {_GATE_ICON.get(verdict, '⚪')} Release Gate: **{heading}**",
             f"Project {untrusted.short(project_id)}, release {untrusted.short(release_id)}."]
    if decision["decided_at"]:
        lines.append(f"Stored snapshot, decided {untrusted.short(decision['decided_at'])}.")
    if verdict is None or verdict == "NOT_EVALUATED":
        lines.append(untrusted.inline(decision["reason"]))
    scorecard = (gate or {}).get("scorecard") if verdict else None
    if scorecard:
        lines += [
            "", "| Evidence | Value |", "|----------|-------|",
            f"| Tests with evidence | {scorecard.get('evidence_count', 0)} of {scorecard.get('denominator', 0)} |",
            f"| Runs | {scorecard.get('run_count', 0)} |",
            f"| Measured (above the evidence floor) | {'yes' if scorecard.get('measured') else 'no'} |",
        ]
    if verdict and decision["reasons"]:
        lines += ["", "### Blocking reasons" if verdict == "NO_GO" else "### Reasons"]
        lines += [f"- {untrusted.inline(r, limit=400)}" for r in decision["reasons"]]
    return _reply("\n".join(untrusted.with_notice(lines)), project_id, None, [decision],
                  "unavailable" if decision["state"] == "unavailable" else "available", max_age_hours)


#: ``list_releases``: releases shown by default, and the most one call shows.
RELEASES_DEFAULT_LIMIT = 50
RELEASES_MAX_LIMIT = 200


def _release_lines(release: dict) -> list[str]:
    """One release of ``GET /api/v1/releases`` as markdown: its id first, every name marked as copied text."""
    version = release.get("version")
    heading = f"### {untrusted.inline(release.get('name'), limit=120, missing='(unnamed)')}"
    if version:
        heading += f" (version {untrusted.short(version)})"
    project = untrusted.inline(release.get("project_name"), limit=120, missing="")
    project_id = untrusted.short(release.get("project_id"), missing="unknown")
    gate = release.get("gate") if isinstance(release.get("gate"), dict) else None
    if gate and gate.get("verdict"):
        verdict = untrusted.short(gate.get("verdict"))
        decided = untrusted.short(str(gate.get("decided_at") or "")[:10], missing="date not recorded")
        gate_text = f"{_GATE_ICON.get(str(gate.get('verdict')), '')} {verdict} (decided {decided})".strip()
    else:
        gate_text = "never evaluated"
    lines = [
        heading,
        f"- **ID:** `{release.get('id')}`" if release_resolver.is_uuid(str(release.get("id")))
        else f"- **ID:** {untrusted.short(release.get('id'))}",
        f"- **Status:** {untrusted.short(release.get('status'), missing='not set')}"
        + (" (the project's active release)" if release.get("is_active") is True else ""),
        f"- **Project:** {project + ' ' if project else ''}(`{project_id}`)",
    ]
    if release.get("planned_date"):
        lines.append(f"- **Planned date:** {untrusted.short(str(release['planned_date'])[:10])}")
    lines += [f"- **Gate:** {gate_text}", f"- **Linked runs:** {release.get('test_run_count') or 0}", ""]
    return lines


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def list_releases(
        project_id: str | None = None,
        status: str | None = None,
        limit: int = RELEASES_DEFAULT_LIMIT,
    ) -> str:
        """
        List releases, newest first, with the id of each. Read-only.

        Use it to find the release that `get_release_gate`, `check_release_readiness`,
        `list_compliance_packs`, `generate_compliance_pack`, `get_chart_data` and
        `get_execution_metrics` take. Those tools also accept a release's exact name
        or version; this tool shows which names exist.

        Args:
            project_id: Optional — one project (id or exact name). Omit for every
                project you can see.
            status: Optional — only releases in this status, for example
                planning, active or released.
            limit: The most releases to show (default 50, max 200). The heading
                says how many there are in all.
        """
        try:
            pid = await release_resolver.resolve_project(project_id)
        except release_resolver.UnresolvedName as exc:
            return release_resolver.unresolved_text(exc)
        params = {"project_id": pid, "status": status.strip().lower() if status and status.strip() else None}
        body = await api.get(api.path("/api/v1/releases"), params=params)
        items = body.get("items") if isinstance(body, dict) else body
        releases = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        scope = f"project `{untrusted.short(pid)}`" if pid else "every project you can see"
        if not releases:
            return f"No releases found in {scope}" + (" with that status." if params["status"] else ".")
        shown = releases[:max(1, min(int(limit), RELEASES_MAX_LIMIT))]
        count = f"{len(shown)} of {len(releases)}" if len(shown) < len(releases) else str(len(releases))
        lines = [f"## Releases ({count}) in {scope}", ""]
        for release in shown:
            lines += _release_lines(release)
        if len(shown) < len(releases):
            lines.append(f"_{len(releases) - len(shown)} older releases are not shown: pass a larger `limit`, a `status` or a `project_id`._")
        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_release_gate(
        release: str,
        project: str | None = None,
        evaluate: bool = False,
        approval_id: str | None = None,
    ) -> dict:
        """
        A release's gate verdict (GO / NO_GO / NOT_EVALUATED; the release
        gate has no conditional verdict) as data: verdict, pass rate, evidence, blockers and when it was decided.
        Reads the stored decision the release page shows; ``evaluate=True``
        records a fresh one first (QA lead or a project API key; it is appended
        to the release's gate history).

        Args:
            release: Release id, or its exact name / version (case-insensitive).
                A name several releases share is an error listing them with
                their ids: never a guess.
            project: Optional project id or name, to narrow a release name.
            evaluate: Record a new verdict before answering (default False).
            approval_id: Browser-approved handoff id returned by the first evaluation call.
                The review lasts about 5 minutes from the first call: the person must
                approve and this call must be repeated within that time.

        Returns ``{ok: true, release_id, evaluated: false}`` when the release
        has never been evaluated, so "not looked at" is never read as a verdict.
        """
        try:
            pid = await release_resolver.resolve_project(project)
            rid = await release_resolver.resolve_release(release, pid)
            if pid and release_resolver.is_uuid(release):
                # UUID resolution is local. Confirm membership even if the caller
                # can read both projects, before an optional evaluation can write.
                details = await api.get(api.path("/api/v1/releases/{release_id}", release_id=rid))
                if not isinstance(details, dict) or details.get("id") != rid or details.get("project_id") != pid:
                    return {"ok": False, "code": "project_mismatch", "detail": "Release is outside the requested project."}
        except release_resolver.UnresolvedName as exc:
            return release_resolver.unresolved_payload(exc)
        except Exception as exc:
            return api.error_payload(exc)
        try:
            if evaluate:
                gate = await write_approval.approved(
                    action="release.evaluate",
                    arguments={"release_id": rid},
                    approval_id=approval_id,
                    dispatch=lambda approval_headers: api.post(
                        api.path(
                            "/api/v1/releases/{release_id}/gate/evaluate",
                            release_id=rid,
                        ),
                        extra_headers=approval_headers,
                    ),
                )
                if write_approval.is_handoff(gate):
                    return gate
                recorded = (gate or {}).get("recorded")
                try:
                    # O-07: the evaluate answer has no decided_at and no display
                    # reasons. The stored gate it just wrote has both.
                    stored = await api.get(api.path("/api/v1/releases/{release_id}/gate", release_id=rid))
                    if isinstance(stored, dict):
                        gate = {**stored, "recorded": recorded}
                except Exception:  # noqa: BLE001 - the evaluate answer still stands
                    pass
            else:
                gate = await api.get(api.path("/api/v1/releases/{release_id}/gate", release_id=rid))
        except httpx.HTTPStatusError as exc:
            # TL-QA-24: the gate route has two 404s. Only "not evaluated yet" is
            # an answer; "Release not found" (or one the caller cannot read) is
            # an error, and used to read as a release awaiting its first verdict.
            if exc.response.status_code == 404 and not evaluate and _never_evaluated(exc.response):
                return {"ok": True, "release_id": rid, "evaluated": False,
                        "detail": "This release has not been evaluated yet; evaluate=True records a verdict (QA lead)."}
            return api.error_payload(exc)
        except Exception as exc:
            return api.error_payload(exc)
        gate = gate or {}
        card = gate.get("scorecard") or {}
        reasons = gate.get("blocking_reasons_display") or gate.get("blocking_reasons") or []
        return {
            "ok": True,
            "release_id": rid,
            "decision_id": gate.get("decision_id"),
            "policy_id": gate.get("policy_id"),
            "evaluated": True,
            "verdict": gate.get("verdict"),
            "recorded": gate.get("recorded"),
            "decided_at": gate.get("decided_at"),
            "pass_rate": card.get("pass_rate"),
            "evidence_count": card.get("evidence_count"),
            "run_count": card.get("run_count"),
            "measured": card.get("measured"),
            "blockers": [_reason_text(r) for r in reasons],
            "blocking_total": gate.get("blocking_total", len(reasons)),
        }

    @mcp.tool()
    async def check_release_readiness(
        project_id: str,
        days: int = DEFAULT_WINDOW_DAYS,
        release_id: str | None = None,
        max_age_hours: int | None = None,
    ) -> Annotated[CallToolResult, ReleaseReadiness]:
        """Read a project's metrics and active release decisions, or one release's stored gate.

        Each release has an evaluated, unevaluated, unavailable or stale state.
        An evaluated NOT_EVALUATED verdict means the stored evidence was insufficient.
        The project pulse is limited to the selected days and carries no release verdict.

        Args:
            project_id: The project's id or its exact name (from list_projects).
            days: How many days back the project metrics cover (default 30).
            release_id: One release's id, or its exact name or version (from list_releases).
                With it, only that release's stored gate decision is returned.
            max_age_hours: Treat a stored decision older than this many hours as stale (1 to 8760).
                Leave out for no age limit.
        """
        if max_age_hours is not None and not 1 <= max_age_hours <= 8760:
            return _reply("max_age_hours must be between 1 and 8760.", project_id, None, [],
                          "unavailable", max_age_hours)
        if release_id is not None:
            return await _release_gate(project_id, release_id, max_age_hours)

        try:
            data = await api.get(api.path("/api/v1/metrics/summary"),
                                 params={"project_id": project_id, "days": days})
        except httpx.HTTPError as exc:
            data = {}
            pulse_error = f"Project metrics could not be read ({_read_error(exc)})."
        else:
            pulse_error = f"No readiness data was returned for project {untrusted.short(project_id)} (no access to it, or no data in the last {days} days)."

        active, active_error = await _active_release_gates(project_id, max_age_hours)
        if not isinstance(data, dict) or not any(key in data for key in SUMMARY_KPIS):
            lines = [pulse_error]
            for release in active:
                lines.append(f"- {untrusted.short(release['name'])}: {release['verdict'] or release['state']}")
            if active_error:
                lines.append(f"The project's in-progress releases could not be read ({active_error}).")
            return _reply("\n".join(untrusted.with_notice(lines)), project_id,
                          {"signal": None, "state": "unavailable", "days": days},
                          active, "unavailable" if active_error else "available", max_age_hours)

        readiness = readiness_of(data)
        band = data.get("release_readiness_band")
        downgrades = [d for d in data.get("release_readiness_downgrades") or [] if isinstance(d, str)]
        pass_rate = kpi_value(data, "avg_pass_rate_7d")
        total_executions = int(kpi_value(data, "total_executions_7d"))

        # D-120: the release answer is the release's stored gate, not the
        # project's windowed signal. Read the in-progress releases first so a
        # NO_GO release leads instead of hiding under an AMBER project.
        no_go = [r for r in active if r["verdict"] == "NO_GO"]

        lines: list[str] = []
        for r in no_go:
            lines += [
                f"## 🔴 Active release {untrusted.short(r['name'])}: **NO_GO**, {_blockers_text(r['blocking_total'])}",
                "*The release's stored gate decision"
                + (f", decided {r['decided_at']}" if r.get("decided_at") else "")
                + ".*",
            ]
            lines += [f"- {untrusted.inline(reason, limit=400)}" for reason in r["reasons"]]
            lines.append("")
        if no_go:
            lines.append(f"### {_project_heading(data, days)}")
        else:
            lines.append(f"## {_project_heading(data, days)}")
        lines += [
            (
                f"*Project signal over the last {days} days — {total_executions} test execution(s); "
                "not a release verdict*"
            ),
            "",
            "### Key Metrics",
            "| Metric | Value |",
            "|--------|-------|",
            # O-08: with no executions there is no rate; 0.0% beside "Pending" read as a failure.
            f"| Avg Pass Rate | **{f'{pass_rate:.1f}%' if total_executions else 'n/a (no executions)'}** |",
            f"| Active Defects | {int(kpi_value(data, 'active_defects'))} |",
            f"| Flaky Tests | {int(kpi_value(data, 'flaky_test_count'))} |",
            f"| New Failures (24h) | {int(kpi_value(data, 'new_failures_24h'))} |",
            f"| Total Executions ({days}d) | {total_executions} |",
        ]

        lines += ["", "### How this verdict was decided"]
        if readiness is None:
            lines.append(f"{PENDING_TEXT}: readiness is assessed once runs land in this window.")
        elif isinstance(band, str) and band:
            lines.append(
                f"The project's release-gate policy puts a {pass_rate:.1f}% pass rate in the "
                f"**{band}** band"
                + ("; a hard cap that fires forces RED." if downgrades else ".")
            )
        else:
            lines.append(
                "No release-gate policy is active for this project, so the server's "
                "built-in readiness rule decided."
            )

        if downgrades:
            lines += ["", "### ❌ Blockers (policy hard caps that fired)"]
            lines += [f"- {describe_downgrade(d)}" for d in downgrades]

        others = [r for r in active if r["verdict"] != "NO_GO"]
        if others or active_error:
            lines += ["", "### Active releases"]
            for r in others:
                if r["state"] in {"stale", "unavailable"}:
                    lines.append(f"- {untrusted.short(r['name'])}: {r['state']} ({r['reason']})")
                elif r["verdict"] is None:
                    lines.append(f"- {untrusted.short(r['name'])}: gate not evaluated yet")
                else:
                    lines.append(
                        f"- {untrusted.short(r['name'])}: {_GATE_ICON.get(r['verdict'], '⚪')} **{r['verdict']}**"
                        + (f", {_blockers_text(r['blocking_total'])}" if r["blocking_total"] else "")
                    )
            if active_error:
                lines.append(f"- The project's in-progress releases could not be read ({active_error}).")

        if not active and not active_error:
            lines.append("No in-progress release has a stored decision for this project.")
        lines += ["", "### Recommendation"]
        if no_go:
            names = ", ".join(untrusted.short(r["name"]) for r in no_go)
            lines.append(
                f"🔴 **No-Go** — the stored gate of {names} says NO_GO. Resolve its blockers, "
                "then record a fresh verdict with `get_release_gate(evaluate=True)`."
            )
        elif readiness is None:
            lines.append("⚪ **No verdict yet** — run the suites for this window first.")
        elif readiness == "GREEN":
            lines.append("The project signal is GREEN. Use the stored decision for the intended release.")
        elif readiness == "AMBER":
            # D-120: AMBER is a project signal, not a release recommendation.
            lines.append(
                "🟡 **AMBER — review first.** The project's recent results sit below the "
                "GREEN band. This is not a release verdict: read the release's own gate "
                "with `get_release_gate` before deciding."
            )
        else:
            lines.append(
                "The project signal is RED. Review the project blockers. "
                "Run `get_top_failing_tests` and `get_defects` for details."
            )

        pulse = {"signal": readiness, "state": "available" if readiness else "pending",
                 "days": days, "band": band, "downgrades": downgrades}
        return _reply("\n".join(untrusted.with_notice(lines)), project_id, pulse,
                      active, "unavailable" if active_error else "available", max_age_hours)


def _blockers_text(count: int) -> str:
    return f"{count} blocker{'' if count == 1 else 's'}"


def _project_heading(data: dict, days: int) -> str:
    """D-120: "Project readiness (last N days)", never "Release Readiness":
    the windowed project signal is not a release's verdict."""
    readiness = readiness_of(data)
    label = f"Project readiness (last {days} days)"
    if readiness is None:
        return f"⚪ {label}: **{PENDING_TEXT}**"
    band = data.get("release_readiness_band")
    band_text = f" (policy band: {band})" if isinstance(band, str) and band else ""
    return f"{_READINESS_ICON.get(readiness, '⚪')} {label}: **{readiness}**{band_text}"


async def _active_release_gates(project_id: str, max_age_hours: int | None) -> tuple[list[dict], str | None]:
    """The project's in-progress releases with their stored gate summary.

    ``GET /api/v1/releases?status=in_progress`` carries each release's last
    recorded gate (``gate``: verdict, blocking reasons and total, decided_at;
    ``null`` when never evaluated). A failure to read them is reported, never
    allowed to sink the project answer.
    """
    try:
        body = await api.get(
            api.path("/api/v1/releases"),
            params={"project_id": project_id, "status": "in_progress"},
        )
    except httpx.HTTPError as exc:
        return [], _read_error(exc)
    items = body.get("items") if isinstance(body, dict) else body
    if not isinstance(items, list):
        return [], "unexpected release list"
    out = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id") or str(item.get("project_id")).lower() != project_id.lower():
            return [], "release list did not confirm the requested project"
        release_id = str(item["id"])
        gate = item.get("gate")
        if "gate" not in item or (gate is not None and not isinstance(gate, dict)):
            decision = _failed_decision(release_id, "Missing release gate detail")
        elif isinstance(gate, dict) and gate.get("release_id", release_id) != release_id:
            decision = _failed_decision(release_id, "Gate summary refers to a different release")
        else:
            decision = _decision(release_id, gate, max_age_hours)
        out.append({**decision, "name": str(item.get("name") or item.get("version") or release_id)})
    return out, None
