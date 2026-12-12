"""HTML and plain-text alternatives for the Trends report.

The email renders ``trends_report_service.build_trends_report``'s payload --
the same payload the Trends PDF renders, read through the page's own service
functions -- so the mailed numbers are the page's (evaluated basis, run
aggregates, UTC days). Each recipient's sections govern the subject, context
block, totals and breakdowns.

The router builds, gates and sends; nothing here raises ``HTTPException``.
Every value in the HTML is ``html.escape``d (project, release, suite and chart
names are untrusted text); the HTML carries no script and no remote image.
"""
from __future__ import annotations

import html as html_lib
from collections.abc import Collection
from datetime import date, datetime, timezone
from typing import Any, Final

from app.services import trends_report_service as report
from app.services.notification.report_project import project_detail_rows
from app.services.report_context import context_fields, has_context, n_of_m_text

#: A relay that has not accepted the message in this long is a 504: "the
#: report may still arrive" (a timeout is not a failure).
SEND_TIMEOUT_S: Final = 20

CHART_LABELS = {
    "daily_breakdown": "Daily Breakdown",
    "pass_rate_trend": "Pass Rate Trend",
    "cumulative_volume": "Cumulative Volume",
    "failure_rate": "Failure Rate",
    "broken_trend": "Broken Tests Trend",
    "skipped_trend": "Skipped Tests Trend",
    "status_pie": "Status Distribution",
}

_CELL = "padding:6px 12px;border-bottom:1px solid #e5e7eb;"
_HEAD = "padding:8px 12px;text-align:left;font-weight:600;"
_TRENDS_SECTIONS = frozenset({"project", "results", "release", "suites", "trends"})
MAX_EMAIL_DAYS = 30
MAX_EMAIL_SUITES = 15
MAX_SCOPE_NAMES = 8


def _e(value: Any) -> str:
    return html_lib.escape("" if value is None else str(value))


def _context_rows(payload: dict, sections: Collection[str]) -> list[tuple[str, str]]:
    rows = project_detail_rows(payload.get("project_details") or {}) if "project" in sections else []
    meta = payload.get("meta")
    if isinstance(meta, dict) and has_context(meta):
        scope = dict(meta["scope"])
        dimensions = {"releases": "Release", "suites": "Test Suite"}
        omitted: dict[str, int] = {}
        for dimension, label in dimensions.items():
            values = scope.get(dimension) or []
            if len(values) > MAX_SCOPE_NAMES:
                scope[dimension] = values[:MAX_SCOPE_NAMES]
                omitted[label] = len(values) - MAX_SCOPE_NAMES
        field_section = {"Project": "project", "Release": "release", "Test Suite": "suites",
                         "Window": "trends", "Pass-rate basis": "results"}
        for field in context_fields({**meta, "scope": scope}):
            if field_section.get(field.label) in sections:
                extra = omitted.get(field.label)
                rows.append((field.label, field.value + (f" (+{extra} more)" if extra else "")))
            elif field.label == "Not filtered by" and _TRENDS_SECTIONS.issubset(sections):
                rows.append((field.label, field.value))
        if "results" in sections:
            rows.append(("Scope", n_of_m_text(meta)))
        if ("results" in sections or "trends" in sections) and any(
            scope.get(key) and field_section[label] not in sections for key, label in dimensions.items()
        ):
            rows.append(("Filters", "Additional filters apply to these figures."))
    return rows


def _context_html(context: list[tuple[str, str]]) -> str:
    if not context:
        return ""
    cell = "padding:4px 12px;border-bottom:1px solid #e5e7eb;vertical-align:top;"
    rows = "".join(
        f'<tr><th scope="row" style="{cell}text-align:left;font-weight:600;">{_e(label)}</th>'
        f'<td style="{cell}">{_e(value)}</td></tr>'
        for label, value in context
    )
    return (
        '<h2 style="font-size:16px;margin:0 0 8px;">Report context</h2>'
        f'<table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:8px;">{rows}</table>'
    )


def _kpis(payload: dict, sections: Collection[str]) -> list[tuple[str, str, str]]:
    numbers = payload if "trends" in sections else {**payload, "pass_rate_delta_pp": None}
    result = []
    for label, value, note in report.kpis(numbers):
        if label == "Suites":
            if "suites" not in sections:
                continue
            if payload.get("suite_count") is not None:
                value = f"{int(payload['suite_count']):,}"
        result.append((label, value, note))
    return result


def _kpis_html(payload: dict, sections: Collection[str]) -> str:
    cells = "".join(
        '<td style="padding:12px;background:#f8fafc;border:1px solid #e5e7eb;vertical-align:top;">'
        f'<div style="font-size:11px;color:#6b7280;">{_e(label)}</div>'
        f'<div style="font-size:22px;font-weight:700;color:#111827;">{_e(value)}</div>'
        + (f'<div style="font-size:11px;color:#6b7280;">{_e(note)}</div>' if note else "")
        + "</td>"
        for label, value, note in _kpis(payload, sections)
    )
    return (
        '<h2 style="font-size:16px;margin:0 0 12px;">Key figures</h2>'
        f'<table style="width:100%;border-collapse:collapse;margin-bottom:12px;"><tr>{cells}</tr></table>'
    )


def _verdict_html(payload: dict) -> str:
    lines = [f'<p style="font-size:14px;font-weight:600;margin:0 0 4px;">{_e(report.verdict_text(payload))}</p>']
    gap = report.gap_text(payload)
    if gap:
        lines.append(f'<p style="font-size:13px;color:#b45309;margin:0 0 4px;">{_e(gap)}</p>')
    return "".join(lines)


def _daily_rows(payload: dict) -> tuple[list[dict], str]:
    days = report.window_days(payload)
    note = f"Showing the latest {MAX_EMAIL_DAYS} of {len(days)} days." if len(days) > MAX_EMAIL_DAYS else ""
    return days[-MAX_EMAIL_DAYS:], note


def _daily_html(payload: dict) -> str:
    days, note = _daily_rows(payload)
    rows = "".join(
        "<tr>"
        f'<td style="{_CELL}">{_e(d["date"])}</td>'
        f'<td style="{_CELL}color:#059669;">{d["passed"]:,}</td>'
        f'<td style="{_CELL}color:#dc2626;">{d["failed"]:,}</td>'
        f'<td style="{_CELL}color:#ea580c;">{d["broken"]:,}</td>'
        f'<td style="{_CELL}color:#d97706;">{d["skipped"]:,}</td>'
        f'<td style="{_CELL}font-weight:600;">{_e(report.pct_text(d["pass_rate"]))}</td>'
        "</tr>"
        for d in days
    )
    head = "".join(
        f'<th style="{_HEAD}">{label}</th>'
        for label in ("Date (UTC)", "Passed", "Failed", "Broken", "Skipped", "Pass rate")
    )
    return (
        '<h2 style="font-size:16px;margin:24px 0 12px;">Daily Breakdown</h2>'
        f'{f"<p>{_e(note)}</p>" if note else ""}'
        '<table style="width:100%;border-collapse:collapse;font-size:13px;">'
        f'<thead><tr style="background:#f3f4f6;">{head}</tr></thead><tbody>{rows}</tbody></table>'
    )


def _suite_rows(payload: dict) -> tuple[list[dict], str]:
    rows = report.suite_rows(payload)
    total = max(int(payload.get("suite_count") or 0), len(rows))
    rows = rows[:MAX_EMAIL_SUITES]
    if not rows:
        return [], "No suites recorded for this window."
    note = f"Showing {len(rows)} of {total} suites, ordered by distinct tests. " if total > len(rows) else ""
    return rows, note + "Failed includes broken."


def _suites_html(payload: dict) -> str:
    suites, note = _suite_rows(payload)
    if not suites:
        return f"<p>{_e(note)}</p>"
    rows = "".join(
        "<tr>"
        f'<td style="{_CELL}">{_e(s["suite_name"])}</td>'
        f'<td style="{_CELL}">{s["passed"]:,}</td>'
        f'<td style="{_CELL}">{s["failed"]:,}</td>'
        f'<td style="{_CELL}">{s["skipped"]:,}</td>'
        f'<td style="{_CELL}font-weight:600;">{_e(report.pct_text(s["pass_rate"]))}</td>'
        "</tr>"
        for s in suites
    )
    head = "".join(
        f'<th style="{_HEAD}">{label}</th>' for label in ("Suite", "Passed", "Failed", "Skipped", "Pass rate")
    )
    return (
        '<h2 style="font-size:16px;margin:24px 0 12px;">Suites</h2>'
        f'<p style="font-size:12px;color:#6b7280;margin:0 0 8px;">{_e(note)}</p>'
        '<table style="width:100%;border-collapse:collapse;font-size:13px;">'
        f'<thead><tr style="background:#f3f4f6;">{head}</tr></thead><tbody>{rows}</tbody></table>'
    )


def _chart_labels(payload: dict) -> list[str]:
    requested = set(payload.get("chart_ids") or ())
    return [label for key, label in CHART_LABELS.items() if key in requested]


def _charts_html(labels: list[str]) -> str:
    if not labels:
        return ""
    items = "".join(f"<li>{_e(label)}</li>" for label in labels)
    return (
        '<p style="font-size:13px;color:#6b7280;margin:16px 0 4px;">Charts included:</p>'
        f'<ul style="margin:4px 0 0;padding-left:20px;font-size:13px;">{items}</ul>'
    )


def _generated(payload: dict) -> str:
    raw = payload.get("generated_at")
    try:
        moment = datetime.fromisoformat(str(raw)) if raw else datetime.now(timezone.utc)
    except ValueError:
        moment = datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def trends_email_subject(payload: dict, sections: Collection[str]) -> str:
    parts = ["Trends report"]
    if "project" in sections and payload.get("project_name"):
        parts.append(" ".join(str(payload["project_name"]).split()))
    if "trends" in sections:
        parts.append(f"last {int(payload.get('window_days') or 0)} days")
    return " — ".join(parts)


def build_trends_email_html(payload: dict, *, sections: Collection[str] = _TRENDS_SECTIONS) -> str:
    """Render only the recipient's selected sections, including in the document title."""
    subject = _e(trends_email_subject(payload, sections))
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{subject}</title></head>
<body style="font-family:Arial,sans-serif;margin:0;padding:20px;background:#f9fafb;color:#111827;">
  <div style="max-width:800px;margin:0 auto;background:white;border-radius:8px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.1);">
    <div style="background:#1d4ed8;padding:24px 32px;">
      <h1 style="color:white;margin:0;font-size:22px;">{subject}</h1>
      {f'<p style="color:#bfdbfe;margin:2px 0 0;font-size:12px;">Generated: {_e(_generated(payload))}</p>' if _TRENDS_SECTIONS.intersection(sections) else ""}
    </div>
    <div style="padding:24px 32px;">
      {_context_html(_context_rows(payload, sections))}
      {_kpis_html(payload, sections) if "results" in sections else ""}
      {_verdict_html(payload) if "trends" in sections else ""}
      {_charts_html(_chart_labels(payload)) if "trends" in sections else ""}
      {_daily_html(payload) if "trends" in sections else ""}
      {_suites_html(payload) if "suites" in sections else ""}
      {"" if _TRENDS_SECTIONS.intersection(sections) else "<p>No report sections are enabled for this email.</p>"}
    </div>
    <div style="padding:16px 32px;background:#f9fafb;border-top:1px solid #e5e7eb;font-size:11px;color:#9ca3af;">
      This report was generated automatically by TestLookup. Do not reply to this email.
    </div>
  </div>
</body>
</html>"""


def build_trends_email_text(payload: dict, *, sections: Collection[str] = _TRENDS_SECTIONS) -> str:
    lines = [trends_email_subject(payload, sections)]
    if _TRENDS_SECTIONS.intersection(sections):
        lines.append(f"Generated: {_generated(payload)}")
    lines.extend(f"{label}: {value}" for label, value in _context_rows(payload, sections))
    if "results" in sections:
        lines.extend(["", "Key figures"])
        for label, value, note in _kpis(payload, sections):
            lines.append(f"{label}: {value}" + (f" ({note})" if note else ""))
    if "trends" in sections:
        lines.extend(["", report.verdict_text(payload)])
        if gap := report.gap_text(payload):
            lines.append(gap)
        if charts := _chart_labels(payload):
            lines.append("Charts: " + ", ".join(charts))
        lines.extend(["", "Daily Breakdown (UTC)"])
        days, note = _daily_rows(payload)
        if note:
            lines.append(note)
        for day in days:
            lines.append(f"{day['date']}: {day['passed']:,} passed, {day['failed']:,} failed, "
                         f"{day['broken']:,} broken, {day['skipped']:,} skipped, "
                         f"pass rate {report.pct_text(day['pass_rate'])}")
    if "suites" in sections:
        suites, note = _suite_rows(payload)
        lines.extend(["", "Suites", note])
        for suite in suites:
            lines.append(f"{suite['suite_name']}: {suite['passed']:,} passed, {suite['failed']:,} failed, "
                         f"{suite['skipped']:,} skipped, pass rate {report.pct_text(suite['pass_rate'])}")
    if not _TRENDS_SECTIONS.intersection(sections):
        lines.append("No report sections are enabled for this email.")
    return "\n".join(lines)


def build_html_report(
    project_name: str,
    days: int,
    chart_ids: list[str],
    trend_data: list[dict],
    meta: dict | None = None,
) -> str:
    """The legacy entry point, now a thin wrapper over :func:`build_trends_email_html`.

    The window ends on the newest day of ``trend_data`` (today when there is
    none) and the summary is computed over those rows alone (no suites): the
    pass rate is the evaluated rate over the totals, never a mean of daily
    rates.
    """
    from app.services.trend_summary_service import summarize, utc_today  # noqa: PLC0415

    dates = sorted(str(row.get("date") or "")[:10] for row in trend_data if row.get("date"))
    try:
        today = date.fromisoformat(dates[-1]) if dates else utc_today()
    except ValueError:
        today = utc_today()
    payload = {
        "project_name": project_name,
        "window_days": days,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "trend": list(trend_data),
        "suites": [],
        "summary": summarize(trend_data, [], days=days, today=today),
        "pass_rate_delta_pp": None,
        "meta": meta,
        "chart_ids": list(chart_ids or []),
    }
    return build_trends_email_html(payload)


async def send_trends_email(
    cfg: dict, recipient: str, subject: str, html: str, *, text_body: str | None = None,
) -> None:
    """Deliver one recipient's rendition through the configured relay and its egress checks."""
    from app.services.notification import email_service

    await email_service.send_html_email(recipient, subject, html, text_body=text_body, smtp_cfg=cfg)
