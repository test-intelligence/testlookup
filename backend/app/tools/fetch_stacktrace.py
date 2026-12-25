"""LangChain tool: fetch the failure of a test: its raw Allure result in MongoDB, else what its row keeps.

Ingestion files a raw result under the uuid of the ALLURE result
(``ingestion._store_raw_allure``); an investigation is bound to the id of the
``test_cases`` row, whose ``source_uuid`` is that uuid. An HTTP upload and a
live session store no raw result, so the row's own message and stack trace
answer for them.
"""
import logging
import uuid
from typing import Any, Optional

from langchain_core.tools import tool
from sqlalchemy import select

from app.db.mongo import Collections, get_mongo_db
from app.models.postgres import TestCase
from app.tools.investigation_context import get_investigation_context
from app.services.evidence_sanitizer import sanitize_reference_text

logger = logging.getLogger("tools.fetch_stacktrace")


async def _test_row(test_case_id: str, run_id: str) -> Optional[Any]:
    """What the test's row says about it, or ``None``: no such row in the run, or no database."""
    from app.db.postgres import AsyncSessionLocal

    try:
        case_uuid, run_uuid = uuid.UUID(test_case_id), uuid.UUID(run_id)
    except ValueError:
        return None
    try:
        async with AsyncSessionLocal() as db:
            return (await db.execute(
                select(
                    TestCase.source_uuid, TestCase.test_name, TestCase.status, TestCase.duration_ms,
                    TestCase.error_message, TestCase.stack_trace,
                ).where(TestCase.id == case_uuid, TestCase.test_run_id == run_uuid)
            )).one_or_none()
    except Exception as exc:  # noqa: BLE001 -- the raw result may still answer
        logger.warning("Stack trace lookup could not read the test's row: %s", type(exc).__name__)
        return None


def _from_the_row(row: Any) -> str:
    return f"""=== Stack Trace ===
Test: {row.test_name}
Status: {str(row.status).lower()}
Duration: {row.duration_ms if row.duration_ms is not None else "not recorded"}{"ms" if row.duration_ms is not None else ""}

Error Message:
{row.error_message or "No error message"}

Stack Trace:
{(row.stack_trace or "No stack trace available")[:3000]}
"""


@tool
async def fetch_allure_stacktrace(test_case_id: str) -> str:
    """
    Retrieve the full assertion failure, exception message, and stack trace
    for a specific test case from its stored test result.
    Use this as the FIRST step in any failure investigation.

    Args:
        test_case_id: The ID of the test case, as given in the question.

    Returns:
        The stack trace and error message as a formatted string.
    """
    context = get_investigation_context()
    if context is None:
        return "Stack trace lookup unavailable: no authorized investigation context."
    if str(test_case_id) != context.test_case_id:
        return "Stack trace lookup denied: requested test is outside the investigation scope."
    row = await _test_row(context.test_case_id, context.run_id)
    missing = f"No Allure result found for test_case_id: {test_case_id}"
    try:
        doc = await get_mongo_db()[Collections.RAW_ALLURE_JSON].find_one({
            "test_case_id": (row.source_uuid if row is not None else None) or context.test_case_id,
            "test_run_id": context.run_id,
        })
    except Exception as exc:  # noqa: BLE001 -- the test's row may still answer
        logger.warning("Stack trace lookup could not read the raw result: %s", type(exc).__name__)
        doc, missing = None, "Stack trace lookup unavailable: the stored test results could not be read."

    if not doc:
        if row is not None and (row.error_message or row.stack_trace):
            return sanitize_reference_text(_from_the_row(row), limit=6000)[0]
        return missing

    raw = doc.get("raw_result", {})
    status_details = raw.get("statusDetails") or {}
    message = status_details.get("message") or "No error message"
    trace = status_details.get("trace") or "No stack trace available"

    steps = raw.get("steps", [])
    failed_steps = [
        f"  - [{s.get('status', '?')}] {s.get('name', 'Unknown step')}"
        for s in steps
        if s.get("status") in ("failed", "broken")
    ]
    steps_info = "\n".join(failed_steps) if failed_steps else "  (no failed steps recorded)"

    attachments = raw.get("attachments", [])
    att_info = f"{len(attachments)} attachment(s) available (screenshots, logs)" if attachments else "No attachments"

    rendered = f"""=== Allure Stack Trace ===
Test: {raw.get('name', 'Unknown')}
Status: {raw.get('status', 'unknown')}
Duration: {raw.get('stop', 0) - raw.get('start', 0)}ms

Error Message:
{message}

Stack Trace:
{trace[:3000]}

Failed Steps:
{steps_info}

Attachments: {att_info}
"""
    safe, _, _ = sanitize_reference_text(rendered, limit=6000)
    return safe
