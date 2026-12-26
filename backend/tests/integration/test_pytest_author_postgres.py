"""Pinned, credential-free author handoff and atomic persistence before checks."""

from dataclasses import asdict
import json
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest
from sqlalchemy import select, update

from app.models.postgres import (
    ChangeRequestSettings,
    GeneratedTestFile as File,
    ManagedTestCase as Case,
)
from app.services import (
    change_snapshots,
    pr_draft_author,
    pytest_author as writer,
    pytest_author_jobs as jobs,
    rag_review_service as reviews,
)
from tests.integration.pr_draft_world import world as world
from tests.services.test_pr_draft_model import configured as configured
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


@pytest.fixture
async def accepted(reviewed):
    w = reviewed
    w.cid, w.second = w.saved.case_ids
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, w.saved.batch_id, w.cid, None, w.lead)
    w.args = (w.sessions, w.pid, w.snapshot, (w.cid,), w.source)
    return w


def output(label="C1"):
    return writer.Proposal(
        files=[
            writer.SourceFile(
                case=label,
                path="tests/test_cart.py",
                content="def test_cart():\n    assert amount() == 2\n",
            )
        ],
        notes="Verify amount",
    )


async def test_replaceable_author_gets_pinned_material_without_host_or_verdict(
    accepted,
):
    w = accepted

    class Other:
        async def write(self, request):
            assert w.sessions.kw["bind"].pool.checkedout() == 0
            assert request.cases[0].id == w.cid and len(request.cases) == 1
            assert request.changes[0][0] == "cart.py"
            assert "github" not in json.dumps(asdict(request), default=str)
            return output()

    result = await jobs.write_for_cases(*w.args, Other())
    assert result.notes == "Verify amount"
    async with w.sessions() as db:
        row = await db.get(File, result.ids[0])
        assert row.state == "pending" and not row.review_visible
        assert row.case_id == w.cid and row.snapshot_id == w.snapshot


async def test_no_unknown_case_or_altered_patch_goes_to_writer(accepted):
    w = accepted
    author = AsyncMock()
    with pytest.raises(HTTPException):
        await jobs.write_for_cases(
            w.sessions, w.pid, w.snapshot, (w.second,), w.source, author
        )
    with pytest.raises(change_snapshots.StaleSnapshot):
        await jobs.write_for_cases(
            *w.args[:-1], w.source.model_copy(update={"files": ()}), author
        )
    author.write.assert_not_awaited()


@pytest.mark.parametrize("change", ["edit", "disable", "wrong_label"])
async def test_never_save_stale_or_out_of_scope_answers(accepted, change):
    w = accepted

    class Interrupted:
        async def write(self, request):
            async with w.sessions.begin() as db:
                if change == "disable":
                    await db.execute(
                        update(ChangeRequestSettings)
                        .where(ChangeRequestSettings.project_id == w.pid)
                        .values(enabled=False)
                    )
                elif change == "edit":
                    await db.execute(
                        update(Case)
                        .where(Case.id == w.cid)
                        .values(version=Case.version + 1)
                    )
            return output("C2" if change == "wrong_label" else "C1")

    with pytest.raises(
        {
            "edit": change_snapshots.StaleSnapshot,
            "disable": pr_draft_author.DraftAuthorBlocked,
            "wrong_label": writer.InvalidProposal,
        }[change]
    ):
        await jobs.write_for_cases(*w.args, Interrupted())
    async with w.sessions() as db:
        assert not await db.scalar(select(File).filter_by(project_id=w.pid))


async def test_builtin_writer_and_accepted_case_flow(accepted, configured):
    from types import SimpleNamespace
    from app.services.pr_draft_model import DraftModel
    from tests.services.test_pr_draft_model import wrap

    w = accepted
    configured.update(provider="ollama", model="local")
    client = wrap(configured)
    client.ainvoke.return_value = SimpleNamespace(
        content=output().model_dump_json(),
        usage_metadata={"input_tokens": 1024, "output_tokens": 60},
    )
    model = await DraftModel.for_project(w.pid)
    receipt = await jobs.write_for_cases(*w.args, writer.PytestAuthor(model))
    assert len(receipt.ids) == 1 and model.calls == 1 and model.cost_usd == 0
    prompt = client.ainvoke.call_args.args[0][1].content
    assert "cart.py" in prompt and "return 2" in prompt
    assert str(w.cid) not in prompt and str(w.second) not in prompt
    async with w.sessions() as db:
        assert not await db.scalar(
            select(File.id).filter_by(project_id=w.pid, review_visible=True)
        )
