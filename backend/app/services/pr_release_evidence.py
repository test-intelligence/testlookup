"""PR review evidence for the exact runs included in a release decision."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeRequest as Change,
    ChangeSnapshot as Snapshot,
    GeneratedTestFile as File,
    GenerationBatch as Batch,
    ManagedTestCase as Case,
    ReleaseGatePolicy as Policy,
    TestCase as Execution,
    TestRun as Run,
)
from app.services.case_automation_identity import automation_fingerprint_expr
from app.services.release_rollup_service import BLOCKING_STATUSES, ReleaseRollup
from app.services.test_case_lifecycle_service import RETIRED_STATES, pr_review_satisfied

RULE = "pr_draft_review"
MAX_ROWS = 10_000


@dataclass
class Review:
    change_id: str
    number: int
    head: str
    pending: int = 0
    accepted: int = 0
    unapproved: int = 0
    rejected: int = 0
    passed: int = 0
    failed: int = 0
    possible_bugs: int = 0
    missing: int = 0

    def decided(
        self, decision: str, approved: bool, result: str | None, bug: bool
    ) -> None:
        if decision == "pending":
            self.pending += 1
        elif decision == "rejected":
            self.rejected += 1
        elif decision == "accepted":
            self.accepted += 1
            self.possible_bugs += int(bug)
            self.unapproved += int(not approved)
            if result in BLOCKING_STATUSES:
                self.failed += 1
            elif approved and result == "PASSED":
                self.passed += 1
            else:
                self.missing += 1

    def verdict(self) -> str:
        if self.pending or self.unapproved or self.failed or self.possible_bugs:
            return "NO_GO"
        if self.missing or not self.passed:
            return "NOT_EVALUATED"
        return "GO"


def enabled(document: dict[str, Any]) -> bool:
    return any(
        isinstance(rule, dict)
        and rule.get("type") == RULE
        and rule.get("enabled", True) is True
        for rule in document.get("rules", [])
    )


async def _matches(db: AsyncSession, project: UUID, run_ids: list[str]):
    # A PR number can be reused across repositories. A merge SHA identifies
    # only the final head. A force push must not lend approval to the new head.
    commit = func.lower(Run.commit_hash)
    return (
        await db.execute(
            select(
                Run.id.label("run"),
                Change.id.label("change"),
                Change.number,
                Snapshot.id.label("snapshot"),
                Snapshot.head_sha,
                Snapshot.state,
            )
            .select_from(Run)
            .join(
                Change,
                and_(
                    Change.project_id == project,
                    func.lower(Run.ci_repo) == func.lower(Change.repository),
                    or_(Run.pr_number.is_(None), Run.pr_number == Change.number),
                ),
            )
            .join(
                Snapshot,
                and_(
                    Snapshot.change_request_id == Change.id,
                    or_(
                        Snapshot.head_sha == commit,
                        and_(
                            Change.merge_sha == commit,
                            Snapshot.head_sha == Change.head_sha,
                        ),
                    ),
                ),
            )
            .where(
                Run.id.in_(run_ids),
                Run.project_id == project,
                func.length(commit).in_((40, 64)),
            )
            .order_by(Change.id, Snapshot.id, Run.id)
            .limit(MAX_ROWS + 1)
        )
    ).all()


async def _cases(db: AsyncSession, project: UUID, snapshots: list[UUID]):
    # Older attempts on the same head can retain human edits and decisions.
    return (
        await db.execute(
            select(
                Case.id,
                Case.pr_draft_decision.label("decision"),
                Case.hidden_from_agents.label("hidden"),
                pr_review_satisfied().label("approved"),
                automation_fingerprint_expr().label("identity"),
                Batch.change_snapshot_id.label("snapshot"),
            )
            .join_from(Case, Batch, Case.generation_batch_id == Batch.id)
            .where(
                Batch.project_id == project,
                Case.project_id == project,
                Batch.change_snapshot_id.in_(snapshots),
                Batch.generation_mode == "pull_request",
                Batch.status == "complete",
                Case.pr_draft_decision.is_not(None),
                or_(
                    Case.pr_draft_decision != "pending",
                    Case.status.not_in(RETIRED_STATES),
                ),
            )
            .limit(MAX_ROWS + 1)
        )
    ).all()


async def _sandbox(db: AsyncSession, project: UUID, ids: list[UUID]):
    # Never select generated source, names, citations or messages. Editing a
    # case invalidates its earlier results. A dismissed bug is no proof of a pass.
    return (
        await db.execute(
            select(
                File.case_id,
                File.state,
                File.checks["bug"]["decision"].as_string().label("decision"),
                (File.checked_digest == File.digest).label("checked"),
            )
            .join_from(File, Case, Case.id == File.case_id)
            .join(Batch, Batch.id == Case.generation_batch_id)
            .join(Snapshot, Snapshot.id == Batch.change_snapshot_id)
            .where(
                File.case_id.in_(ids),
                File.project_id == project,
                Case.project_id == project,
                Batch.project_id == project,
                Batch.change_attempt == Snapshot.attempt,
                # A later human approval cannot silently dismiss an unresolved report.
                or_(File.case_version == Case.version, File.state == "possible_bug"),
                File.attempt == Snapshot.attempt,
                File.head_sha == Snapshot.head_sha,
                File.base_sha == Snapshot.base_sha,
            )
            .order_by(File.case_id, File.created_at.desc(), File.id.desc())
            .limit(MAX_ROWS + 1)
        )
    ).all()


async def _results(db: AsyncSession, runs: list[str], identities: set[str]):
    # Preserve failures across skipped retries. Conflicting executions within
    # one run are conservative. Run order comes from the release rollup.
    rows = (
        await db.execute(
            select(Execution.test_run_id, Execution.test_fingerprint, Execution.status)
            .where(
                Execution.test_run_id.in_(runs),
                Execution.test_fingerprint.in_(identities),
            )
            .limit(MAX_ROWS + 1)
        )
    ).all()
    outcomes: dict[tuple[UUID, str], str] = {}
    for run, identity, status in rows:
        key = run, identity
        if status in BLOCKING_STATUSES or (status == "PASSED" and key not in outcomes):
            outcomes[key] = status
    return outcomes, len(rows) > MAX_ROWS


async def collect(
    db: AsyncSession, project: UUID, rollup: ReleaseRollup
) -> dict[str, Any]:
    """Freeze only aggregate decisions for the release. Never inherit a system-wide opt-in."""
    policy = (
        await db.execute(
            select(Policy)
            .where(
                Policy.project_id == project,
                Policy.is_active.is_(True),
                Policy.is_draft.is_(False),
            )
            .order_by(Policy.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    evidence: dict[str, Any] = {
        "required": bool(policy and enabled(policy.rules)),
        "policy_version": policy.version if policy else None,
        "policy_id": str(policy.id) if policy else None,
        "verdict": "NOT_EVALUATED",
        "changes": [],
        "unmatched_runs": len(rollup.run_ids),
        "incomplete": rollup.truncated or bool(rollup.incomplete_runs),
    }
    if not rollup.run_ids:
        return evidence

    matches = await _matches(db, project, rollup.run_ids)
    candidates: dict[UUID, set[UUID]] = defaultdict(set)
    for item in matches:
        candidates[item.run].add(item.snapshot)
    matched = {run: next(iter(ids)) for run, ids in candidates.items() if len(ids) == 1}
    evidence["unmatched_runs"] -= len(matched)
    reviews: dict[UUID, Review] = {}
    for item in matches:
        if item.run in matched:
            reviews[item.snapshot] = Review(
                str(item.change), item.number, item.head_sha
            )
            if item.state != "drafted":
                evidence["incomplete"] = True
    if not reviews:
        return evidence
    cases = await _cases(db, project, list(reviews))
    files = await _sandbox(
        db, project, [c.id for c in cases if c.decision == "accepted"]
    )
    identities = {
        c.identity
        for c in cases
        if not c.hidden and c.identity and c.decision == "accepted"
    }
    results, limited = await _results(db, rollup.run_ids, identities)
    if limited or max(len(matches), len(cases), len(files)) > MAX_ROWS:
        evidence["incomplete"] = True

    ci: dict[tuple[UUID, str], str] = {}
    order = {UUID(str(key)): i for i, key in enumerate(rollup.run_ids)}
    for (run, identity), status in sorted(
        results.items(), key=lambda pair: order[pair[0][0]]
    ):
        if run in matched:
            ci[matched[run], identity] = status
    bugs: set[UUID] = set()
    failed: set[UUID] = set()
    sandbox: dict[UUID, str | None] = {}
    for file in files:
        if file.checked and file.state == "possible_bug":
            if not file.decision:
                bugs.add(file.case_id)
            if file.decision != "dismissed":
                failed.add(file.case_id)
        sandbox.setdefault(
            file.case_id,
            "PASSED" if file.checked and file.state == "accepted" else None,
        )
    for case in cases:
        result = None if case.hidden else ci.get((case.snapshot, case.identity))
        if case.id in failed:
            result = "FAILED"
        elif case.hidden:
            result = sandbox.get(case.id)
        reviews[case.snapshot].decided(
            case.decision, case.approved, result, case.id in bugs
        )

    evidence["changes"] = [asdict(row) for row in reviews.values()]
    signals = {row.verdict() for row in reviews.values()}
    if "NO_GO" in signals:
        evidence["verdict"] = "NO_GO"
    elif (
        signals == {"GO"}
        and not evidence["incomplete"]
        and not evidence["unmatched_runs"]
    ):
        evidence["verdict"] = "GO"
    return evidence
