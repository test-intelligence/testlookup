# ruff: noqa: F811 - pytest fixtures imported from another test module are requested by name
"""One whole Fixer run on real rows: who gets a turn, what the model's answer leads to, and how a run ends.

Real: the project's policy, the quarantine list, the patch checks, the pull request steps, the attempts and the ledger.
Replaced: the model (``world.answer``), the sandbox (``FakeRunner``) and GitHub (the repository of
``test_fixer_pull_requests.py``). ``tests/test_fixer_pipeline_e2e.py`` covers the stages on a fake session.
"""
from __future__ import annotations

import base64
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import delete, select, text, update

from app.agents.fixer import pipeline, workflow
from app.agents.fixer.runners import FakeRunner
from app.core.config import settings
from app.db import postgres
from app.models import postgres as m
from app.models.postgres import AgentConfig, AgentInvestigation, AgentRun, FixAttempt, FlakyQuarantineRequest
from app.services import agent_investigation_service, fixer_service, memory_recall
from tests.agents.test_fixer_pull_requests import AFTER, BEFORE, PATCH, PATH, github, integration, open_pr  # noqa: F401
from tests.integration_world_fakes import T0, add_project, add_run, open_world
from tests.worker_task_fakes import LockRedis

GOOD = {"can_fix": True, "patch": PATCH, "reasoning": "Wait for the payment instead of sleeping."}
DECLINED = "model declined to propose a test-only fix"
RECALL = memory_recall.recall_failure_history
ROUTES = Path(__file__).parents[3] / "frontend" / "src" / "App.tsx"


@pytest.fixture
async def world(monkeypatch, github):
    """Two projects with a GitHub repository each; ``run()`` starts a Fixer run the way the button does."""
    async def token(_db, _project_id, **_kw):
        return SimpleNamespace(token="tok-1")

    async def get_llm(**_kw):
        return SimpleNamespace(ainvoke=ainvoke)

    async def ainvoke(prompt):
        here.asked.append(prompt)
        if isinstance(here.answer, Exception):
            raise here.answer
        return SimpleNamespace(content=here.answer, usage_metadata={"input_tokens": 100, "output_tokens": 50})

    async def no_history(*_a, **_kw):
        return {"has_history": False}

    redis = LockRedis()
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.github_auth.get_github_token", token)
    monkeypatch.setattr("app.services.llm_factory.get_llm", get_llm)
    monkeypatch.setattr("app.services.memory_recall.recall_failure_history", no_history)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    async with open_world() as maker:
        for module in (postgres, workflow):
            monkeypatch.setattr(module, "AsyncSessionLocal", maker)
        here = SimpleNamespace(maker=maker, github=github, asked=[], answer=json.dumps(GOOD), redis=redis)
        here.project, here.other = await add_project(maker), await add_project(maker, "Other")

        async def save(*rows):
            async with maker() as db:
                db.add_all(rows)
                await db.commit()

        async def policy(mode="suggest", *, enabled=True, **budgets):
            await save(AgentConfig(project_id=here.project, agent_id="fixer", enabled=enabled, mode=mode, config_version=1, config={
                "extensions": {"fixer": {"runner": {"type": "docker", "runner_image": "python:3.12"}, "budgets": budgets}}}))

        async def quarantine(fingerprint, flip_rate, project=None, status="QUARANTINED"):
            await save(FlakyQuarantineRequest(project_id=project or here.project, test_fingerprint=fingerprint, status=status,
                                              test_name=f"test_{fingerprint}", flip_rate=flip_rate, flip_window_size=20))

        async def rows(model):
            """In the order in which they were written."""
            async with maker() as db:
                return list((await db.execute(select(model).order_by(text("rowid")))).scalars())

        async def run(runner=None, generate_fn=None):
            async with maker() as db:
                await fixer_service.gate_fixer_run(db, here.project)
            return await workflow.run_fixer_run(str(here.project), str(uuid.uuid4()), "manual",
                                                runner_override=runner or FakeRunner(), generate_fn=generate_fn)

        async def outcomes():
            return {row.test_fingerprint: row.status for row in await rows(FixAttempt)}

        here.save, here.policy, here.quarantine, here.rows, here.run, here.outcomes = save, policy, quarantine, rows, run, outcomes
        await save(integration(here.project), integration(here.other))
        yield here


# ── a turn for whom ──────────────────────────────────────────────────────────


async def test_the_shakiest_quarantined_test_of_the_project_gets_the_pull_request(world):
    await world.policy(max_tests_per_run=1)
    await world.quarantine("calm", 0.1)
    await world.quarantine("shaky", 0.9)
    await world.quarantine("foreign", 1.0, world.other)
    await world.quarantine("released", 1.0, status="RELEASED")
    await world.run()
    [attempt], [entry] = await world.rows(FixAttempt), await world.rows(AgentRun)
    assert (attempt.test_fingerprint, attempt.status, attempt.pr_state, attempt.pr_number) == ("shaky", "pr_opened", "open", 7)
    assert (attempt.validation_reruns, attempt.validation_passed, attempt.attempt_no) == (5, 5, 1)
    assert attempt.completed_at is not None and attempt.ledger_run_id == entry.id
    assert (entry.project_id, entry.status, entry.mode, entry.trigger, entry.tokens) == (world.project, "completed", "suggest", "manual", 150)
    assert (entry.actions_proposed, entry.actions_taken) == (["fix test_shaky"], [attempt.pr_url])
    [pull] = world.github.pulls
    assert world.github.branches[pull["head"]][PATH] == AFTER and pull["draft"] is True
    assert "test_shaky" in world.asked[0] and "90% over 20 runs" in world.asked[0]


async def test_no_more_pull_requests_are_opened_than_the_project_allows(world):
    await world.policy(max_concurrent_open_prs=1)
    await world.quarantine("first", 0.9)
    await world.quarantine("second", 0.5)
    await world.save(FixAttempt(project_id=world.other, fixer_run_id=uuid.uuid4(), test_fingerprint="x", status="pr_opened", pr_state="open"))
    await world.run()
    outcomes = await world.outcomes()
    assert (outcomes["first"], outcomes["second"], len(world.github.pulls)) == ("pr_opened", "validated", 1)
    [second] = [row for row in await world.rows(FixAttempt) if row.test_fingerprint == "second"]
    assert "max_concurrent_open_prs reached" in second.reason and second.pr_url is None


async def used_up(world, fingerprint, status, times=2):
    await world.save(*[FixAttempt(project_id=world.project, fixer_run_id=uuid.uuid4(), test_fingerprint=fingerprint, status=status,
                                  attempt_no=n + 1) for n in range(times)])


async def test_a_test_that_used_up_its_attempts_is_not_sent_to_the_model_again(world):
    await world.policy(max_attempts_per_test=2)
    await world.quarantine("tried", 0.9)
    await used_up(world, "tried", "failed_validation")
    result = await world.run()
    assert (result["counters"]["skipped_budget"], result["counters"]["selected"], world.asked) == (1, 0, [])
    assert "max_attempts_per_test (2) reached" in (await world.rows(FixAttempt))[-1].reason


async def test_a_run_that_skipped_a_test_did_not_use_up_one_of_its_attempts(world):
    await world.policy(max_attempts_per_test=2)
    await world.quarantine("tried", 0.9)
    await used_up(world, "tried", "skipped_budget")
    await world.run()
    assert (await world.outcomes())["tried"] == "pr_opened" and len(world.asked) == 1


async def test_a_test_that_used_up_its_attempts_does_not_keep_the_place_of_another(world):
    """The list was cut before the attempts were counted: three hopeless tests kept every place."""
    await world.policy(max_tests_per_run=1, max_attempts_per_test=2)
    await world.quarantine("tried", 0.9)
    await world.quarantine("waiting", 0.5)
    await used_up(world, "tried", "failed_validation")
    await world.run()
    assert (await world.outcomes()).get("waiting") == "pr_opened"


async def test_a_patch_refused_for_touching_product_code_counts_as_an_attempt(world):
    """It did not count, so the model was asked about the same test in every run."""
    await world.policy(max_attempts_per_test=2)
    await world.quarantine("tried", 0.9)
    world.answer = json.dumps({**GOOD, "patch": PATCH.replace("tests/test_pay.py", "src/pay.py")})
    for _ in range(3):
        await world.run()
    assert len(world.asked) == 2


# ── what the model is told, and its answer ───────────────────────────────────


async def test_the_model_is_told_what_a_person_said_about_the_failures_of_this_test(world, monkeypatch):
    async def nothing_similar(*_a, **_kw):
        return []

    monkeypatch.setattr(memory_recall, "recall_failure_history", RECALL)
    monkeypatch.setattr(memory_recall, "_fetch_similar", nothing_similar)
    await world.policy()
    await world.quarantine("shaky", 0.9)
    for hour, project, cause in ((1, world.project, "The payment is confirmed late."), (2, world.other, "Their network is slow.")):
        run, analysis = await add_run(world.maker, project, {"shaky": ("FAILED", "boom")}), uuid.uuid4()
        async with world.maker() as db:
            case = await db.scalar(select(m.TestCase.id).where(m.TestCase.test_run_id == run))
        await world.save(m.AIAnalysis(id=analysis, test_case_id=case, failure_category="PRODUCT_BUG", confidence_score=40),
                         m.AIFeedback(analysis_id=analysis, test_case_id=case, rating="incorrect",
                                      corrected_category="AUTOMATION_DEFECT", corrected_root_cause=cause,
                                      created_at=T0 + timedelta(hours=hour)))
    await world.run()
    [prompt] = world.asked
    assert "human corrected to AUTOMATION_DEFECT \u2014 The payment is confirmed late." in prompt
    assert "Their network" not in prompt


@pytest.mark.parametrize("answer", [
    f"```json\n{json.dumps(GOOD)}\n```", f"```\n{json.dumps(GOOD)}\n```", f"Here is the fix: {json.dumps(GOOD)} Done.",
], ids=["fenced json", "fenced", "in a sentence"])
async def test_the_patch_is_found_however_the_model_wraps_it(answer, world):
    await world.policy("shadow")
    await world.quarantine("a", 0.5)
    world.answer = answer
    await world.run()
    [attempt] = await world.rows(FixAttempt)
    assert (attempt.status, attempt.patch) == ("validated", PATCH)
    assert world.github.pulls == [], "shadow mode opens nothing"


@pytest.mark.parametrize(("answer", "reason", "tokens"), [
    (json.dumps({"can_fix": False, "patch": PATCH, "reasoning": "The product is slow."}), "The product is slow.", 150),
    ("I cannot help with that.", DECLINED, 150), ('{"can_fix": true, "patch": ', DECLINED, 150),
    ('{"can_fix": true, "patch": oops}', DECLINED, 150), ('{"can_fix": true, "patch": " ", "reasoning": ""}', "no fix generated", 150),
    (TimeoutError("https://llm.internal.example/v1 timed out"), "generation error: TimeoutError", 0),
], ids=["declined", "no json", "cut off", "broken json", "empty patch", "no answer"])
async def test_an_answer_without_a_patch_runs_nothing_and_says_why(answer, reason, tokens, world):
    await world.policy()
    await world.quarantine("a", 0.5)
    world.answer = answer
    runner = FakeRunner()
    result = await world.run(runner)
    [attempt], [entry] = await world.rows(FixAttempt), await world.rows(AgentRun)
    assert (attempt.status, attempt.reason, attempt.patch) == ("error", reason, None)
    assert (runner.received_specs, world.github.pulls, result["counters"]["error"], entry.tokens) == ([], [], 1, tokens)


async def test_offline_the_model_is_not_asked(world, monkeypatch):
    await world.policy()
    await world.quarantine("a", 0.5)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    await world.run()
    [attempt] = await world.rows(FixAttempt)
    assert attempt.status == "error" and "AI_OFFLINE_MODE is enabled" in attempt.reason
    assert (world.asked, world.github.requests) == ([], [])


# ── how it ends ──────────────────────────────────────────────────────────────


async def test_a_fix_whose_pull_request_fails_stays_validated_and_the_token_stays_out(world, monkeypatch):
    def refuse(request):
        if request.url.path.endswith("/pulls"):
            raise httpx.ConnectError("proxy refused tok-1")
        return world.github(request)

    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(refuse)))
    await world.policy()
    await world.quarantine("a", 0.5)
    result = await world.run()
    [attempt], [entry] = await world.rows(FixAttempt), await world.rows(AgentRun)
    assert (attempt.status, attempt.pr_state, attempt.pr_url, attempt.completed_at is None) == ("validated", None, None, False)
    assert attempt.reason.startswith("validated; PR open failed: proxy refused") and "tok-1" not in attempt.reason
    assert (result["counters"]["pr_opened"], entry.actions_taken, entry.status) == (0, [], "completed")


async def test_without_a_readable_github_setting_the_fix_is_still_validated(world, monkeypatch):
    async def unreadable(*_a, **_kw):
        raise RuntimeError("the stored token cannot be decrypted")

    monkeypatch.setattr("app.services.github_auth.get_github_token", unreadable)
    await world.policy()
    await world.quarantine("a", 0.5)
    await world.run()
    [attempt] = await world.rows(FixAttempt)
    assert attempt.status == "validated" and "GitHub integration unavailable" in attempt.reason


async def test_a_policy_switched_off_before_the_worker_starts_leaves_one_skipped_entry(world):
    await world.policy()
    await world.quarantine("a", 0.5)

    async def switch_off():
        async with world.maker() as db:
            await db.execute(update(AgentConfig).values(enabled=False))
            await db.commit()

    async with world.maker() as db:
        await fixer_service.gate_fixer_run(db, world.project)
    await switch_off()
    result = await workflow.run_fixer_run(str(world.project), str(uuid.uuid4()), "scheduled:daily", runner_override=FakeRunner())
    [entry] = await world.rows(AgentRun)
    assert (result["status"], entry.status, entry.summary) == ("skipped", "skipped", "fixer disabled — nothing run")
    assert (await world.rows(FixAttempt), world.asked, world.redis.data) == ([], [], {})


async def test_a_policy_switched_off_during_a_run_stops_it_before_the_next_test(world):
    await world.policy("shadow")
    for fingerprint, flip_rate in (("first", 0.9), ("second", 0.5), ("third", 0.4)):
        await world.quarantine(fingerprint, flip_rate)

    class SwitchedOffMeanwhile(FakeRunner):
        async def run_validation(self, spec):
            async with world.maker() as db:
                await db.execute(update(AgentConfig).values(enabled=False))
                await db.commit()
            return await super().run_validation(spec)

    await world.run(SwitchedOffMeanwhile())
    assert await world.outcomes() == {"first": "validated", "second": "skipped_budget"}
    assert "kill switch" in (await world.rows(FixAttempt))[-1].reason and len(world.asked) == 1


async def test_a_crashed_run_says_so_in_the_ledger_and_gives_its_lock_back(world):
    async def crash(**_kw):
        raise MemoryError("patch too large")

    await world.policy()
    await world.quarantine("a", 0.5)
    assert (await world.run(generate_fn=crash))["status"] == "error"
    [entry] = await world.rows(AgentRun)
    assert entry.status == "error" and "MemoryError: patch too large" in entry.summary
    assert world.redis.data == {}


@pytest.mark.parametrize("meanwhile", ["the model writes", "the patch is run", "the pull request is opened"])
async def test_an_attempt_deleted_during_a_run_does_not_stop_the_run(meanwhile, world, monkeypatch):
    open_draft_pr = pipeline.open_draft_pr

    async def reached(step, fingerprint):
        if (step, fingerprint) == (meanwhile, "first"):
            async with world.maker() as db:
                await db.execute(delete(FixAttempt).where(FixAttempt.test_fingerprint == "first"))
                await db.commit()

    async def write(*, candidate, **kw):
        await reached("the model writes", candidate.test_fingerprint)
        return await pipeline.generate_candidate_patch(candidate=candidate, **kw)

    async def deliver(*, candidate, **kw):
        await reached("the pull request is opened", candidate.test_fingerprint)
        return await open_draft_pr(candidate=candidate, **kw)

    class Sandbox(FakeRunner):
        async def run_validation(self, spec):
            await reached("the patch is run", spec.test_identity.test_selector.removeprefix("test_"))
            return await super().run_validation(spec)

    monkeypatch.setattr(pipeline, "open_draft_pr", deliver)
    await world.policy()
    await world.quarantine("first", 0.9)
    await world.quarantine("second", 0.5)
    assert (await world.run(Sandbox(), write))["status"] == "completed"
    assert await world.outcomes() == {"second": "pr_opened"}


async def test_after_a_crash_nothing_is_shown_as_running_and_the_next_run_may_start(world):
    """The attempt it was working on stayed 'generating', and the next run was refused for an hour."""
    async def crash(**_kw):
        raise MemoryError("patch too large")

    await world.policy()
    await world.quarantine("a", 0.5)
    await world.run(generate_fn=crash)
    [attempt] = await world.rows(FixAttempt)
    assert attempt.status in FixAttempt.TERMINAL_STATUSES and attempt.completed_at is not None
    assert (await world.run())["status"] == "completed"


async def test_what_a_dead_worker_left_behind_is_closed_by_the_next_run(world):
    """The attempt read as running for good: nothing but the worker that held it ever ended it."""
    long_ago = datetime.now(timezone.utc) - timedelta(hours=2)
    of = {"fixer_run_id": uuid.uuid4(), "created_at": long_ago}
    await world.save(FixAttempt(project_id=world.project, test_fingerprint="cut off", status="validating", **of),
                     FixAttempt(project_id=world.project, test_fingerprint="no pull request yet", status="validated", **of),
                     FixAttempt(project_id=world.other, test_fingerprint="elsewhere", status="validating", **of),
                     FixAttempt(project_id=world.project, test_fingerprint="at work", status="validating", fixer_run_id=uuid.uuid4(),
                                created_at=datetime.now(timezone.utc)))
    await world.policy()
    await workflow.run_fixer_run(str(world.project), str(uuid.uuid4()), "scheduled:daily", runner_override=FakeRunner())
    found = {row.test_fingerprint: (row.status, row.reason, row.completed_at is not None) for row in await world.rows(FixAttempt)}
    assert found == {"cut off": ("error", "the worker stopped during this attempt", True),
                     "no pull request yet": ("validated", None, True),
                     "elsewhere": ("validating", None, False), "at work": ("validating", None, False)}


# ── the way back to the run ──────────────────────────────────────────────────


async def test_a_reviewer_on_github_can_follow_the_link_to_the_run(world):
    """The link was a path without the address of this installation."""
    await world.policy()
    await world.quarantine("a", 0.5)
    await world.run()
    assert f"Ledger: {settings.public_base_url}/" in world.github.pulls[0]["body"]


@pytest.mark.skipif(not ROUTES.is_file(), reason="frontend not present in this checkout")
@pytest.mark.parametrize("agent", ["fixer", "investigator"])
async def test_the_details_of_an_entry_in_the_ledger_are_a_page_that_exists(agent, world):
    """'Open details' on Settings > Agent activity ended at 'Page not found'."""
    if agent == "fixer":
        await world.policy()
        await world.run()
    else:
        run = await add_run(world.maker, world.project, {})
        async with world.maker() as db:
            investigation = AgentInvestigation(project_id=world.project, run_id=run, status="completed", mode="shadow", triggered_by="manual")
            db.add(investigation)
            await db.flush()
            await agent_investigation_service.record_agent_run(db, investigation, status="completed", summary="Done.")
            await db.commit()
    [entry] = await world.rows(AgentRun)
    pages = re.findall(r"\{ path: '([^':]+(?:/:?[^':]+)*)'", ROUTES.read_text(encoding="utf-8"))
    assert "runs/:runId" in pages, "the routes were read"
    path = urlsplit(entry.details_path).path
    assert [page for page in pages if re.fullmatch("/" + re.sub(r":\w+", "[^/]+", page), path)], entry.details_path


# ── the end of a pull request ────────────────────────────────────────────────


async def test_a_merged_pull_request_frees_its_place_also_when_the_test_was_never_analysed(world):
    """It stayed 'open' for good while no feedback could be stored for it."""
    await world.policy(max_concurrent_open_prs=1)
    await world.quarantine("first", 0.9)
    await world.run()
    world.github.pulls[0].update(state="closed", merged_at="2026-01-01T00:00:00Z")
    await pipeline.poll_open_fixer_prs()
    [attempt] = await world.rows(FixAttempt)
    assert attempt.pr_state == "merged"


async def test_two_sweeps_that_overlap_learn_from_a_merged_pull_request_once(world, monkeypatch):
    await add_run(world.maker, world.project, {"pay": ("FAILED", "boom")})
    [case] = await world.rows(m.TestCase)
    await world.save(m.AIAnalysis(test_case_id=case.id, failure_category="FLAKY", confidence_score=80), FixAttempt(
        project_id=world.project, fixer_run_id=uuid.uuid4(), test_fingerprint="pay", status="pr_opened", pr_state="open", pr_number=7))
    others = []

    async def answer(_request):
        if not others:
            others.append("started")
            others.append(await pipeline.poll_open_fixer_prs())
        return httpx.Response(200, json={"state": "closed", "merged_at": "2026-01-01T00:00:00Z"})

    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    mine = await pipeline.poll_open_fixer_prs()
    assert (others[1]["merged"], mine["merged"], len(await world.rows(m.AIFeedback))) == (1, 0, 1)


@pytest.mark.parametrize("trouble", [httpx.Response(404), httpx.Response(502, text="<html>"), httpx.ConnectError("no route")])
async def test_a_pull_request_that_cannot_be_read_stays_open_and_the_others_are_followed(trouble, world, monkeypatch):
    def answer(request):
        if not request.url.path.endswith("/pulls/1"):
            return httpx.Response(200, json={"state": "open"})
        if isinstance(trouble, Exception):
            raise trouble
        return trouble

    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    await world.save(*[FixAttempt(project_id=project, fixer_run_id=uuid.uuid4(), test_fingerprint=str(number), status="pr_opened",
                                  pr_state="open", pr_number=number) for number, project in ((1, world.project), (2, world.other))])
    assert await pipeline.poll_open_fixer_prs() == {"checked": 2, "merged": 0, "closed": 0}
    assert [row.pr_state for row in await world.rows(FixAttempt)] == ["open", "open"]


@pytest.mark.parametrize("why", ["no token", "blocked address"])
async def test_a_project_whose_repository_may_not_be_asked_is_left_out_of_the_sweep(why, world, monkeypatch):
    asked = []

    async def token(_db, project_id, **_kw):
        return None if (why, project_id) == ("no token", world.other) else SimpleNamespace(token="tok-1")

    async def refused(url, **_kw):
        return "private address" if why == "blocked address" and url.endswith("/pulls/8") else None

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"state": "open"})

    monkeypatch.setattr("app.services.github_auth.get_github_token", token)
    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", refused)
    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    await world.save(*[FixAttempt(project_id=project, fixer_run_id=uuid.uuid4(), test_fingerprint=str(number), status="pr_opened",
                                  pr_state="open", pr_number=number) for number, project in ((8, world.other), (7, world.project))])
    await pipeline.poll_open_fixer_prs()
    assert [path.rsplit("/", 1)[1] for path in asked] == ["7"]
    assert [row.pr_state for row in await world.rows(FixAttempt)] == ["open", "open"]


# ── the patch and the pull request steps ─────────────────────────────────────


@pytest.mark.parametrize(("step", "response", "reason"), [
    ("GET ", httpx.Response(404), "repo lookup HTTP 404"), ("GET /git/ref", httpx.Response(200, json={}), "no base sha"),
    ("POST /pulls", httpx.Response(503, text="<html>"), "pull create HTTP 503: "),
])
async def test_an_unusable_answer_of_github_ends_the_delivery_with_its_reason(step, response, reason, github):
    github.fail[step] = response
    assert await open_pr() == {"error": reason} and github.pulls == []


@pytest.mark.parametrize(("patch", "reason"), [
    (PATCH + "diff --git a/tests/a.py b/tests/b.py\nrename from tests/a.py\nrename to tests/b.py\n", "patch refused (unsupported diff header"),
    ("@@ -1 +1 @@\n-a\n+b\n", "patch names no file to change"),
], ids=["hidden rename", "no file"])
async def test_a_patch_that_cannot_be_delivered_as_it_was_run_is_refused_without_a_request(patch, reason, github):
    assert (await open_pr(patch=patch))["error"].startswith(reason) and github.requests == []


@pytest.mark.parametrize("comment", ["# f\u00fcr K\u00e4ufer".encode("latin-1"), b"# part 1\x0c# part 2"], ids=["latin-1", "form feed"])
async def test_the_pull_request_changes_only_the_lines_of_the_patch(comment, github):
    """A file in another encoding, or with a form feed, was also changed where the patch did not touch it."""
    stored, wanted = BEFORE.encode() + comment + b"\n", AFTER.encode() + comment + b"\n"
    github.fail["GET /contents"] = httpx.Response(200, json={
        "sha": github.sha(BEFORE), "content": base64.b64encode(stored).decode()})
    await open_pr()
    written = [base64.b64decode(json.loads(request.content)["content"]) for request in github.requests if request.method == "PUT"]
    assert written == [wanted]


async def test_a_patch_is_cut_into_files_where_git_cuts_it(github):
    """A form feed inside a line of the patch ended the line, and the patch did not match its own file."""
    stored = BEFORE.replace("assert paid()", "assert paid()  # part 1\x0c# part 2")
    github.branches["trunk"][PATH] = stored
    patch = PATCH.replace("assert paid()", "assert paid()  # part 1\x0c# part 2")
    assert "error" not in await open_pr(patch=patch)
    assert github.branches[github.pulls[0]["head"]][PATH] == stored.replace("sleep(1)", "wait_for(paid)")


@pytest.mark.parametrize(("base", "hunks", "expected"), [
    ("a\nb\nc\nd\n", "@@ -1,2 +1,2 @@\n-a\n+A\n b\n@@ -4 +4 @@\n-d\n+D\n", "A\nb\nc\nD\n"),
    ("a\nb", "@@ -2 +2 @@\n-b\n\\ No newline at end of file\n+B\n\\ No newline at end of file\n", "a\nB"),
    ("a\n\nb\n", "@@ -1,3 +1,3 @@\n a\n\n-b\n+B\n", "a\n\nB\n"),
    ("a\nb\n", "@@ -1 +1 @@\n-x\n+A\n", None), ("a\nb\n", "@@ -3 +3 @@\n-c\n+C\n", None),
    ("a\nb\nc\n", "@@ -2,2 +2,2 @@\n-b\n+B\n c\n@@ -1 +1 @@\n-a\n+A\n", None),
], ids=["two places", "no newline", "empty context line", "other text", "past the end", "out of order"])
def test_a_hunk_is_applied_exactly_or_the_file_is_not_touched(base, hunks, expected):
    assert pipeline.apply_unified_diff(base, hunks) == expected


@pytest.mark.parametrize(("path", "pattern", "matches"), [
    ("tests/a1.py", "tests/a?.py", True), ("tests/a/.py", "tests/a?.py", False), ("tests/a.py", "tests/a?.py", False),
    ("tests/x/a.py", "tests/*.py", False), ("tests/x/a.py", "tests/**", True), ("a.test.ts", "**/*.test.*", True),
])
def test_a_test_glob_means_what_it_says(path, pattern, matches):
    assert pipeline.glob_match(path, pattern) is matches
