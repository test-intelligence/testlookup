"""Regenerate the offline samples with the backend environment and PYTHONPATH=backend."""

import asyncio
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.core.pass_rate import canonical_pass_rate
from app.models.email_report_content import SECTIONS
from app.models.postgres import NotificationEventType, UserRole
from app.services import consolidated_email_report as consolidated
from app.services.notification import email_service
from app.services.notification.manager import _run_email_content, _run_message
from app.services.notification.report_content import CEILINGS, effective_settings
from app.services.report_distribution_policy import AI_NOTICE_REVIEWED

OUT = Path(__file__).resolve().parent
BASE = "https://testlookup.example.test"
SENT_AT = datetime(2026, 12, 11, 14, 8, tzinfo=UTC)
SECTION_LABELS = {
    "project": "Project details",
    "run": "Run and build details",
    "results": "Test result totals",
    "suites": "Suite breakdown",
    "failures": "Failing tests and diagnostics",
    "release": "Release and quality gate",
    "ai": "AI analysis",
    "trends": "Trends and comparisons",
}
SUMMARY_LABELS = {
    "project": "Project names",
    "run": "Run counts",
    "results": "Test result totals",
    "suites": "Suite breakdown",
}
SAMPLE_SMTP = {
    "enabled": True,
    "host": "smtp.example.test",
    "from_address": "reports@example.test",
}


def sample_id(name):
    return uuid5(NAMESPACE_URL, f"{BASE}/samples/{name}")


def run_snapshot():
    run_id = sample_id("run-142")
    run_url = f"{BASE}/runs/{run_id}"
    suites = [
        {"name": "Payments", "passed": 10, "failed": 1, "broken": 1, "skipped": 0},
        {"name": "Checkout", "passed": 12, "failed": 1, "broken": 0, "skipped": 1},
        {"name": "Receipts", "passed": 5, "failed": 0, "broken": 0, "skipped": 1},
    ]
    counts = Counter()
    for suite in suites:
        suite["total"] = sum(
            suite[key] for key in ("passed", "failed", "broken", "skipped")
        )
        counts.update({key: value for key, value in suite.items() if key != "name"})
    counts["pass_rate"] = canonical_pass_rate(
        counts["passed"], counts["failed"], counts["broken"]
    )
    failures = [
        {
            "name": "test_discount_applied_once",
            "suite": "Checkout",
            "class_name": "CartTotals",
            "status": "FAILED",
            "duration_ms": 1180,
            "error": "Expected a $10.00 discount. The cart deducted $20.00.",
            "category": "PRODUCT_BUG",
            "is_new": True,
            "assignee": "alex",
            "ai_root_cause": "The cart recalculation applies the same promotion twice.",
            "ai_confidence": 92,
        },
        {
            "name": "test_retry_preserves_payment",
            "suite": "Payments",
            "class_name": "PaymentRetry",
            "status": "FAILED",
            "duration_ms": 2240,
            "error": "Expected one authorization after retry. Found two.",
            "category": "PRODUCT_BUG",
            "is_new": True,
            "assignee": "morgan",
            "ai_root_cause": "The retry creates a fresh idempotency key for the same payment.",
            "ai_confidence": 87,
        },
        {
            "name": "test_gateway_callback",
            "suite": "Payments",
            "class_name": "GatewayCallbacks",
            "status": "BROKEN",
            "duration_ms": 15000,
            "error": "The staging gateway callback timed out after 15 seconds.",
            "category": "INFRASTRUCTURE",
            "ai_category": True,
            "is_new": False,
            "flaky": True,
            "quarantined": True,
            "assignee": "riley",
            "ai_root_cause": "The staging callback worker exhausted its connection pool.",
            "ai_confidence": 76,
        },
    ]
    for failure in failures:
        failure["id"] = str(sample_id(failure["name"]))
        failure["link"] = f"{run_url}/tests/{failure['id']}"
    assert len(failures) == counts["failed"] + counts["broken"]
    return {
        "project": {
            "id": str(sample_id("checkout-web")),
            "name": "Checkout Web",
            "slug": "checkout-web",
            "description": "Web checkout for cart totals, payment authorization, and order receipts.",
            "status": "Active",
            "start": "2026-09-01",
            "end": "2026-12-18",
        },
        "run": {
            "id": str(run_id),
            "build_number": "142",
            "status": "FAILED",
            "suite": "Checkout",
            "branch": "main",
            "commit": "8a3f71c92b04",
            "environment": "staging",
            "framework": "playwright",
            "trigger": "ci",
            "source": "sdk",
            "ci_provider": "github_actions",
            "ci_repo": "example/checkout-web",
            "pr_number": 317,
            "ci_actor": "checkout-ci",
            "ci_run_url": "https://ci.example.test/checkout-web/runs/142",
            "started_at": "2026-12-11T14:00:00+00:00",
            "finished_at": "2026-12-11T14:06:12+00:00",
            "duration_ms": 372000,
            "ingestion_complete": True,
            "rejected_results": 0,
        },
        "counts": dict(counts),
        "suites": suites,
        "suite_total": len(suites),
        "failures": failures,
        "failing_total": len(failures),
        "new_failures": sum(f["is_new"] for f in failures),
        "categories": dict(Counter(f["category"] for f in failures)),
        "human_categories": dict(
            Counter(
                "UNKNOWN" if f.get("ai_category") else f["category"] for f in failures
            )
        ),
        "previous": {
            "build_number": "141",
            "pass_rate": canonical_pass_rate(29, 0, 1),
            "failed": 1,
            "link": f"{BASE}/runs/{sample_id('run-141')}",
        },
        "links": {
            "run": run_url,
            "failures": f"{run_url}?status=FAILED",
            "broken": f"{run_url}?status=BROKEN",
            "analysis": f"{run_url}?tab=analysis",
            "release_gate": f"{BASE}/release-gate/{run_id}",
        },
        "release": {
            "name": "December Checkout",
            "version": "2.14",
            "status": "in_progress",
            "link": f"{BASE}/releases/{sample_id('december-checkout')}",
            "verdict": "NO_GO",
            "live": True,
            "blocking_count": 2,
            "blocking_from_this_run": 2,
            "pass_rate": canonical_pass_rate(45, 2, 1),
            "distinct_tests": 50,
            "evidence_count": 48,
            "run_count": 3,
            "measured": True,
            "quarantined_failures": 1,
            "open_defects": 0,
            "blocking_defects": 0,
            "blocking_reasons": [
                f"{f['name']} ({f['suite']}) is FAILED" for f in failures if f["is_new"]
            ],
        },
        "ai_allowed": True,
        "ai_notice": AI_NOTICE_REVIEWED,
        "ai_summary": {
            "headline": "Discount and payment retry regressions",
            "summary": "Two new failures affect the amount charged or the number of authorizations.",
            "takeaways": ["The gateway timeout recurred and remains quarantined."],
            "actions": [
                "Trace promotion application during cart recalculation.",
                "Verify that a retried payment reuses its first idempotency key.",
            ],
            "dominant_failure": "Duplicate checkout operations",
            "signal": "RED",
            "risk_score": 78,
        },
    }


def consolidated_snapshot(checkout_sections, orders_sections, *, filter_checkout=False):
    # Checkout Web covers builds 141 and 142. Both projects have a Payments
    # suite so the examples also exercise grouping suites by their project.
    def summary(name, counts_by_suite, selected, sections):
        rows = []
        totals = Counter()
        for suite, passed, failed, broken, skipped in counts_by_suite:
            if selected and suite not in selected:
                continue
            stats = {
                "passed": passed,
                "failed": failed,
                "broken": broken,
                "skipped": skipped,
            }
            stats["total"] = sum(stats.values())
            totals.update(stats)
            rows.append(consolidated.SuiteSummary(suite, consolidated.Counts(**stats)))
        return consolidated.project_summary(
            name=name,
            selected_suites=selected,
            runs=2,
            counts=consolidated.Counts(**totals),
            suites=tuple(rows),
            suite_count=len(rows),
            sections=sections,
        )

    checkout = summary(
        "Checkout Web",
        [
            ("Payments", 21, 1, 2, 0),
            ("Checkout", 25, 1, 0, 2),
            ("Receipts", 10, 0, 0, 2),
        ],
        ("Payments", "Checkout") if filter_checkout else (),
        checkout_sections,
    )
    orders = summary(
        "Orders API",
        [
            ("Payments", 20, 0, 0, 0),
            ("Order lifecycle", 15, 3, 0, 2),
            ("Fulfillment", 10, 1, 1, 0),
        ],
        (),
        orders_sections,
    )
    start, end = consolidated.reporting_window(7, SENT_AT)
    return consolidated.ConsolidatedReport(
        start, end, tuple(p for p in (checkout, orders) if p is not None)
    )


def save_message(message, folder, slug):
    message.set_boundary(f"testlookup-sample-{folder}-{slug}")
    wire = message.as_bytes(policy=policy.SMTP)
    prefix = OUT / folder / slug
    prefix.with_suffix(".eml").write_bytes(wire)
    parsed = BytesParser(policy=policy.default).parsebytes(wire)
    for subtype, suffix in (("plain", ".txt"), ("html", ".html")):
        part = parsed.get_body(preferencelist=(subtype,))
        prefix.with_suffix(suffix).write_bytes(part.get_payload(decode=True))
    return {
        "id": slug,
        "subject": str(parsed["Subject"]),
        "recipient": str(parsed["To"]),
    }


async def save_consolidated_message(capture, slug, address, report):
    subject, html, plain = consolidated.render_consolidated_email(report)
    await email_service.send_html_email(
        address, subject, html, text_body=plain, smtp_cfg=SAMPLE_SMTP
    )
    return save_message(capture.await_args.args[0], "consolidated", slug)


async def generate():
    report = run_snapshot()
    event = NotificationEventType.RUN_FAILED
    project, run, counts = report["project"], report["run"], report["counts"]
    metadata = {
        "project_name": project["name"],
        "build_number": run["build_number"],
        "pass_rate": counts["pass_rate"],
        "total_tests": counts["total"],
        "failed_tests": counts["failed"],
        "dashboard_url": report["links"]["run"],
    }
    title, body = _run_message(event, **metadata)
    roles = []
    summary_roles = []
    (OUT / "roles").mkdir(exist_ok=True)
    (OUT / "consolidated").mkdir(exist_ok=True)
    # Capture the actual multipart message at the SMTP boundary. All samples
    # share one render time, including the timestamp inside the HTML footer.
    with (
        patch.object(
            email_service.aiosmtplib, "send", new_callable=AsyncMock
        ) as capture,
        patch.object(email_service, "_assert_smtp_allowed", new_callable=AsyncMock),
        patch.object(email_service, "datetime", wraps=datetime) as clock,
    ):
        clock.now.return_value = SENT_AT
        assert set(CEILINGS) == set(UserRole) - {UserRole.AGENT}
        for role in CEILINGS:
            selected = effective_settings((role,), (role,), {}, None).selected
            subject, intro, projected = _run_email_content(
                sample_id("checkout-web"),
                report,
                selected,
                event,
                title,
                body,
                metadata,
            )
            slug = role.value.lower().replace("_", "-")
            address = f"{slug}@example.test"
            key = f"run-outbox:{sample_id('outbox-142')}:{sample_id('user-' + slug)}:email:{event.value}"
            await email_service.send_notification(
                address,
                subject,
                intro,
                event.value,
                projected,
                smtp_cfg=SAMPLE_SMTP,
                delivery_id=hashlib.sha256(key.encode()).hexdigest(),
            )
            label = role.value.replace("_", " ").title().replace("Qa ", "QA ")
            roles.append(
                {
                    **save_message(capture.await_args.args[0], "roles", slug),
                    "label": label,
                    "sections": [
                        section for section in SECTIONS if section in selected
                    ],
                }
            )
            summary = await save_consolidated_message(
                capture,
                slug,
                address,
                consolidated_snapshot(selected, selected),
            )
            summary_roles.append(
                {
                    **summary,
                    "label": label,
                    "sections": [s for s in SUMMARY_LABELS if s in selected],
                }
            )
        lead = (UserRole.QA_LEAD,)
        checkout_policy = effective_settings(lead, lead, {}, None).selected
        orders_policy = effective_settings(lead, (UserRole.VIEWER,), {}, None).selected
        await save_consolidated_message(
            capture,
            "mixed-roles",
            "mixed-roles@example.test",
            consolidated_snapshot(checkout_policy, orders_policy, filter_checkout=True),
        )
    stamp = datetime.fromisoformat(run["started_at"]).strftime("%d %b %Y · %H:%M UTC")
    manifest = {
        "project": project["name"],
        "build": f"#{run['build_number']}",
        "runDate": stamp,
        "roles": roles,
        "sections": SECTION_LABELS,
        "consolidated": {
            "project": "Checkout Web and Orders API",
            "windowLabel": "7-day summary",
            "dates": "5–11 Dec 2026 · UTC",
            "roles": summary_roles,
            "sections": SUMMARY_LABELS,
        },
    }
    (OUT / "report-data.js").write_text(
        "window.emailReportSample = "
        + json.dumps(manifest, indent=2, ensure_ascii=False)
        + ";\n",
        encoding="utf-8",
    )
    files = ["index.html", "report-data.js"]
    for folder, entries in (
        ("roles", roles),
        ("consolidated", [*summary_roles, {"id": "mixed-roles"}]),
    ):
        for role in entries:
            files.extend(
                f"{folder}/{role['id']}.{ext}" for ext in ("eml", "html", "txt")
            )
    with ZipFile(OUT.with_suffix(".zip"), "w") as archive:
        for name in files:
            member = ZipInfo(name, date_time=SENT_AT.timetuple()[:6])
            archive.writestr(
                member, (OUT / name).read_bytes(), compress_type=ZIP_DEFLATED
            )


if __name__ == "__main__":
    asyncio.run(generate())
