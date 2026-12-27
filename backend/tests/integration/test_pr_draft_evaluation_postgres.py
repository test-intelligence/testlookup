"""Ensure benchmark reads never borrow another project's budget or create accounts."""

import pytest
from sqlalchemy import select

from app.db import postgres
from app.models.postgres import ChangeRequestSettings, GitHubIntegration, User
from app.services import github_webhook_auth, pr_draft_author
from tests import pr_draft_evaluation as evaluation
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_material_postgres import ready as ready

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_historical_run_requires_this_project_and_live_authority(
    ready, monkeypatch
):
    w = ready
    monkeypatch.setattr(postgres, "get_session_factory", lambda: w.sessions)
    with pytest.raises(ValueError, match="not bound"):
        await evaluation.project_policy(w.pid)
    async with w.sessions.begin() as db:
        repo = await db.scalar(select(GitHubIntegration).filter_by(project_id=w.pid))
        repo.repo_owner, repo.repo_name = "test-intelligence", "testlookup"
        rules = await db.get(ChangeRequestSettings, w.pid)
        rules.excluded_paths = ["private/*"]
        rules.target_hash = github_webhook_auth.binding(repo)
        rules.max_cases = 4
    assert await evaluation.project_policy(w.pid) == (
        ("private/*",),
        4,
        w.lead.id,
        rules.target_hash,
    )
    async with w.sessions.begin() as db:
        assert not await db.scalar(select(User.id).filter_by(pr_draft_project_id=w.pid))
        (await db.get(User, w.lead.id)).is_active = False
    with pytest.raises(pr_draft_author.DraftAuthorBlocked):
        await evaluation.project_policy(w.pid)
