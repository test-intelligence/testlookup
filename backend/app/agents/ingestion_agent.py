"""
Ingestion Agent — Stage 1 of the offline pipeline.

Validates that the test run data is fully ingested, extracts the list of
failed/broken tests, and enriches the workflow state with run metadata.
"""
import structlog

from sqlalchemy import select

from app.agents.base import BaseAgent
from app.db.postgres import AsyncSessionLocal
from app.models.agent_contracts import IngestionAgentOutput, validate_agent_contract
from app.services.run_input_fingerprint import run_input_fingerprint
from app.models.postgres import TestCase, TestRun, TestStatus

logger = structlog.get_logger("agents.ingestion")

_FAILED_STATUSES = {TestStatus.FAILED, TestStatus.BROKEN}


def _failure_subset(state: dict) -> set[str] | None:
    """The run configuration's failure ids (W14 AGT-07), or None for every failure."""
    overrides = state.get("run_overrides")
    failure_ids = overrides.get("failure_ids") if isinstance(overrides, dict) else None
    if not isinstance(failure_ids, list) or not failure_ids:
        return None
    return {str(failure_id) for failure_id in failure_ids}


class IngestionAgent(BaseAgent):
    stage_name = "ingestion"

    async def run(self, state: dict) -> dict:
        pipeline_run_id = state["pipeline_run_id"]
        test_run_id = state["test_run_id"]

        await self.mark_stage_running(pipeline_run_id)
        await self.broadcast_progress(
            state["project_id"],
            {"status": "running", "message": "Validating ingested test data…"},
        )

        try:
            run_data, all_failed_ids = await self._extract_run_data(test_run_id)
            # W14 AGT-07: a deep run configuration may name a subset of the
            # run's failing results; every later stage sees only those (order
            # kept). The fingerprint below still covers the FULL list: it
            # fingerprints the run, not the selection.
            subset = _failure_subset(state)
            failed_ids = (
                [failed_id for failed_id in all_failed_ids if failed_id in subset]
                if subset is not None
                else all_failed_ids
            )
            # The authoritative read is what every downstream route keys off:
            # zero failures skips analysis entirely, and the failure count sets
            # the fan-out width. Record what was actually seen.
            if subset is not None:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="ingestion_scope",
                    chosen="subset",
                    rationale=(
                        f"{run_data['total_tests']} test(s) persisted, "
                        f"{len(all_failed_ids)} failed/broken; the run configuration "
                        f"selects {len(failed_ids)} of them"
                    ),
                    alternatives=["validated"],
                    context={
                        "total_tests": run_data["total_tests"],
                        "failed_count": len(failed_ids),
                        "failed_count_full": len(all_failed_ids),
                        "run_status": run_data.get("status"),
                    },
                )
            else:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="ingestion_scope",
                    chosen="validated",
                    rationale=(
                        f"{run_data['total_tests']} test(s) persisted, "
                        f"{len(failed_ids)} failed/broken"
                    ),
                    context={
                        "total_tests": run_data["total_tests"],
                        "failed_count": len(failed_ids),
                        "run_status": run_data.get("status"),
                    },
                )
            result_data = {"total_tests": run_data["total_tests"], "failed_count": len(failed_ids)}
            if subset is not None:
                result_data["failed_count_full"] = len(all_failed_ids)
            await self.mark_stage_done(pipeline_run_id, result_data=result_data)
            await self.broadcast_progress(
                state["project_id"],
                {
                    "status": "completed",
                    "message": f"Ingestion validated: {run_data['total_tests']} tests, {len(failed_ids)} failures",
                },
            )
            # F-8: fingerprint what the authoritative read actually saw. Ten
            # capabilities declare RunEvidenceBundleV1 as their input but the
            # bundle is only built terminally, so specialists re-query the same
            # TestRun row in their own sessions at their own moment. If the row
            # moves mid-run they silently disagree. The terminal stage compares
            # against this to find out whether that happens in practice.
            output = {
                "test_run_data": run_data,
                "branch": run_data.get("branch"),
                "failed_test_ids": failed_ids,
                "run_input_fingerprint": run_input_fingerprint(run_data, all_failed_ids),
                "total_tests": run_data["total_tests"],
                "pass_rate": run_data.get("pass_rate") or 0.0,
                "ingestion_enriched": True,
                "completed_stages": ["ingestion"],
                "errors": [],
                "current_stage": "anomaly_detection",
            }
            return validate_agent_contract(
                IngestionAgentOutput,
                output,
                agent_name=self.stage_name,
                confidence=100,
                decision_reason="Validated persisted test run facts and failed test IDs",
            )
        except Exception as exc:
            error_msg = f"Ingestion agent error: {exc}"
            logger.error(error_msg, exc_info=True)
            # A failed ingestion hands every later stage an empty run: zero
            # failed ids, zero tests. Without this the pipeline looks like a
            # clean run rather than a blind one.
            await self.log_decision(
                pipeline_run_id,
                decision_point="ingestion_scope",
                chosen="failed",
                rationale="run facts could not be read; downstream stages receive an empty run",
                alternatives=["validated"],
                context={"error_type": type(exc).__name__},
            )
            await self.mark_stage_done(pipeline_run_id, error=error_msg)
            output = {
                "ingestion_enriched": False,
                "branch": None,
                "failed_test_ids": [],
                "total_tests": 0,
                "pass_rate": 0.0,
                "errors": [error_msg],
                "completed_stages": ["ingestion"],
                "current_stage": "anomaly_detection",
            }
            return validate_agent_contract(
                IngestionAgentOutput,
                output,
                agent_name=self.stage_name,
                fallback_used=True,
                confidence=0,
                decision_reason=error_msg,
            )

    async def _extract_run_data(self, test_run_id: str) -> tuple[dict, list[str]]:
        """Fetch test run metadata and IDs of all failed/broken tests."""
        async with AsyncSessionLocal() as db:
            run_result = await db.execute(
                select(TestRun).where(TestRun.id == test_run_id)
            )
            run = run_result.scalar_one_or_none()
            if not run:
                raise ValueError(f"TestRun {test_run_id} not found")

            # Get failed test IDs
            cases_result = await db.execute(
                select(TestCase.id, TestCase.test_name, TestCase.class_name,
                       TestCase.suite_name, TestCase.severity, TestCase.error_message)
                .where(
                    TestCase.test_run_id == test_run_id,
                    TestCase.status.in_([s.value for s in _FAILED_STATUSES]),
                )
                # A capped analysis takes the first of these: without an order a
                # second read of the same run could analyse other failures.
                .order_by(TestCase.created_at, TestCase.id)
            )
            failed_rows = cases_result.all()

            run_data = {
                "id": str(run.id),
                "build_number": run.build_number,
                "branch": run.branch,
                "jenkins_job": run.jenkins_job,
                "total_tests": run.total_tests,
                "passed_tests": run.passed_tests,
                "failed_tests": run.failed_tests,
                "skipped_tests": run.skipped_tests,
                "broken_tests": run.broken_tests,
                "unknown_tests": run.unknown_tests,
                "pass_rate": run.pass_rate,
                "duration_ms": run.duration_ms,
                "status": getattr(run.status, "value", run.status) or "UNKNOWN",
            }
            failed_ids = [str(row.id) for row in failed_rows]

            return run_data, failed_ids
