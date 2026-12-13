"""The scheduled email subscription applies the same topic choices to both parts and attachments."""
from unittest.mock import AsyncMock

import pytest

from app.models.email_report_content import SECTIONS
from app.services import analysis_report_service
from app.services.notification.digest_email import compose_digest_email

DIGEST = {
    "project_name": "Payments & QA", "period": "weekly", "avg_pass_rate": 42.5,
    "scope": {"source": "saved_view", "view_name": "Internal launch", "suites": ["Vault suite"]},
    "delta": {"new_failures": 4, "new_failures_top": ["<private test>"], "quarantine_debt": {"active": 3}},
    "release_verdict": {"release_name": "Canary release", "verdict": "GO"},
    "schedule_type": "WEEKLY_RETRO", "retro_narrative": "Private analysis",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("sections", "included", "excluded"), [
    ({"project", "results"}, ["Payments", "42.5%"], ["private test", "Vault suite", "Canary release", "Private analysis"]),
    ({"ai"}, ["Private analysis"], ["42.5%", "flaky tests recovered", "Canary release", "Payments"]),
    ({"release"}, ["Canary release"], ["Payments", "42.5%", "private test", "Private analysis"]),
    (set(), ["Your scheduled quality digest is ready"], ["Payments", "42.5%", "private test", "Canary release", "Private analysis"]),
])
async def test_scheduled_email_applies_choices_to_both_parts_and_full_attachment(monkeypatch, sections, included, excluded):
    build = AsyncMock()
    monkeypatch.setattr(analysis_report_service, "build_digest_report_attachment", build)
    html, text, files = await compose_digest_email(None, "project", "weekly", DIGEST, frozenset(sections), attach_report=True)
    for part in (html, text):
        assert all(value in part for value in included)
        assert all(value not in part for value in excluded)
        assert "full analysis attachment" in part
    assert files is None
    build.assert_not_awaited()


@pytest.mark.asyncio
async def test_full_project_digest_escapes_html_and_keeps_its_attachment(monkeypatch):
    monkeypatch.setattr(analysis_report_service, "build_digest_report_attachment", AsyncMock(return_value=("quality.html", "report")))
    digest = {k: v for k, v in DIGEST.items() if k != 'scope'}
    html, text, files = await compose_digest_email(None, 'project', 'weekly', digest, frozenset(SECTIONS), attach_report=True)
    assert 'Payments &amp; QA' in html and '&lt;private test&gt;' in html
    assert 'Payments & QA' in text and '<private test>' in text
    assert 'Private analysis' in html and 'Private analysis' in text
    assert files == [('quality.html', 'report', 'text/html')]


@pytest.mark.asyncio
async def test_review_enforcement_withholds_unreviewable_aggregate_analysis_and_attachment(monkeypatch):
    monkeypatch.setattr('app.services.notification.digest_email.gate_enforced', lambda: True)
    build = AsyncMock()
    monkeypatch.setattr(analysis_report_service, 'build_digest_report_attachment', build)
    digest = dict(DIGEST, top_blockers=['Model blocker'], top_clusters=[{'label': 'Model cluster'}],
                  delta={'investigations': {'completed': 1, 'top': [{'run_build': 'hidden-build'}]}})
    html, text, files = await compose_digest_email(None, 'project', 'weekly', digest, frozenset(SECTIONS), attach_report=True)
    for body in (text, html):
        assert 'human review is required' in body and '42.5%' in body
        assert all(value not in body for value in ('Private analysis', 'Model blocker', 'Model cluster', 'hidden-build'))
    assert files is None
    build.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(('sections', 'hidden'), [
    ({'release', 'failures'}, ['Model blocker', 'Model cluster', 'Model gate change', 'Private suite in debt review']),
    ({'ai'}, ['Private build number', 'Private suite in debt review']),
])
async def test_mixed_origin_digest_sections_require_all_relevant_topics(sections, hidden):
    digest = dict(DIGEST, top_blockers=['Model blocker'], top_clusters=[{'label': 'Model cluster'}],
                  delta={'gate_change': {'from': 'Model gate change', 'to': 'GO'},
                         'investigations': {'completed': 1, 'top': [{'run_build': 'Private build number'}]}},
                  flaky_debt_review={'teams': [{'text': 'Private suite in debt review'}]})
    html, text, _ = await compose_digest_email(None, 'project', 'weekly', digest, frozenset(sections), attach_report=False)
    for value in hidden:
        assert value not in html and value not in text
