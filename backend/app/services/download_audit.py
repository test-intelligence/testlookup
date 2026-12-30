"""Audit rows for downloads of bulk project data.

A project export can hold members' e-mail addresses and the whole test
history; a compliance pack is signed release evidence. Creating either was
recorded, taking a copy was not, so after an account or a key was misused
nothing durable said which archives had left. Each download now adds one
``settings_audit_log`` row naming the archive, the project and who took it.

The functions build the row and stage nothing: the route adds it and commits
before the first byte is sent, so a download that cannot be recorded is not
served.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

EXPORT_DOWNLOADED = "export_downloaded"
PACK_DOWNLOADED = "pack_downloaded"
TEST_AUDIT_EXPORT_DOWNLOADED = "test_audit_export_downloaded"
#: TM-2 E2 / E3 / E5 / E4: the test-management data exports (``settings_audit_log.action`` holds 30 characters).
TEST_HISTORY_DOWNLOADED = "test_history_downloaded"
PLAN_RESULTS_DOWNLOADED = "plan_results_downloaded"
TRACEABILITY_DOWNLOADED = "traceability_downloaded"
TEST_CASES_DOWNLOADED = "test_cases_downloaded"
#: TM-3 V3: one baseline's case list.
TEST_BASELINE_DOWNLOADED = "test_baseline_downloaded"
#: TM-5 X4: one file attached to a result of a test plan run.
TEST_EVIDENCE_DOWNLOADED = "test_evidence_downloaded"
#: TM-6 L4: one file attached to a test case.
TEST_CASE_FILE_DOWNLOADED = "test_case_file_downloaded"
#: TM-1 I7: the report of one import of test cases.
IMPORT_REPORT_DOWNLOADED = "test_import_report_downloaded"

#: How the caller proved who they are.
VIA_SESSION = "session"
VIA_TICKET = "ticket"


def _actor_name(actor: Any) -> Optional[str]:
    if actor is None:
        return None
    return getattr(actor, "username", None) or getattr(actor, "email", None)


def export_download_row(job: Any, *, actor: Any = None, actor_id: Optional[uuid.UUID] = None, via: str):
    """One project-export download: the job, its project and size, and the account that took it."""
    from app.models.postgres import SettingsAuditLog  # noqa: PLC0415

    return SettingsAuditLog(
        setting_key=f"project_export:{getattr(job, 'id', '')}",
        action=EXPORT_DOWNLOADED,
        actor_id=getattr(actor, "id", None) or actor_id,
        actor_name=_actor_name(actor),
        changed_fields=[
            f"project_id={getattr(job, 'project_id', None) or ''}",
            f"bytes={getattr(job, 'bytes', None) if getattr(job, 'bytes', None) is not None else ''}",
            f"via={via}",
        ],
    )


def pack_download_row(pack: Any, *, actor: Any = None):
    """One compliance-pack download, with the identifiers that match it to an exported copy."""
    from app.services.compliance_pack_lifecycle import pack_audit_row  # noqa: PLC0415

    return pack_audit_row(pack, PACK_DOWNLOADED, actor=actor)


def audit_trail_download_row(
    *, project_id: uuid.UUID, actor: Any, fmt: str, rows: int, sha256: str, subject: Optional[str] = None,
    via: Optional[str] = None,
):
    """One export of a project's test-management audit trail: who took which selection, and its digest.

    Recorded here and not in ``test_case_audit_logs``: an export that wrote to
    the trail it reads would change the next export of the same selection.
    ``subject`` (``job:<id>``) and ``via`` name a file that was written in the background.
    """
    from app.models.postgres import SettingsAuditLog  # noqa: PLC0415

    return SettingsAuditLog(
        setting_key=f"test_audit_export:{project_id}",
        action=TEST_AUDIT_EXPORT_DOWNLOADED,
        actor_id=getattr(actor, "id", None),
        actor_name=_actor_name(actor),
        changed_fields=[
            f"project_id={project_id}", f"format={fmt}", f"rows={rows}", f"sha256={sha256}",
            *([f"subject={subject}"] if subject else []), *([f"via={via}"] if via else []),
        ],
    )


def test_data_download_row(
    *, action: str, project_id: Any, actor: Any, fmt: str, rows: int, subject: Optional[str] = None,
    via: Optional[str] = None,
):
    """One download of test-management data (version history, a plan's results, the requirement links,
    a large case export, a file attached to a result): who took what, in which format, and how many rows.

    ``subject`` names the one thing exported when there is one (``case:<id>``, ``plan:<id>``, ``job:<id>``,
    ``file:<id>``).
    Recorded here and never in ``test_case_audit_logs``: an export is not a change to the catalogue, and a
    read that wrote to the trail would change the next audit export of the same selection.
    """
    from app.models.postgres import SettingsAuditLog  # noqa: PLC0415

    fields = [f"project_id={project_id}", f"format={fmt}", f"rows={rows}"]
    if subject:
        fields.append(f"subject={subject}")
    if via:
        fields.append(f"via={via}")
    return SettingsAuditLog(
        setting_key=f"test_management_export:{project_id}",
        action=action,
        actor_id=getattr(actor, "id", None),
        actor_name=_actor_name(actor),
        changed_fields=fields,
    )
