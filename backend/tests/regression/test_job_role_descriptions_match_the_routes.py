"""The role picker says what a job role can do today (issue 952).

A job role holds many permissions, but most routes still ask for a rank, on
which it counts as a viewer. The descriptions promised the permissions. This
pins which of them the code checks: when a route starts (or stops) checking
one, update ``frontend/src/content/roles.ts``, the two role tables in the
guides, and then the sets here.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.permissions import ROLE_PERMISSION_CONDITIONS, ROLE_PERMISSIONS, Permission
from app.models.postgres import UserRole

pytestmark = pytest.mark.regression
ROOT = Path(__file__).resolve().parents[3]

ANALYSIS, CORRECT, DEFECT = Permission.ANALYSIS_TRIGGER, Permission.CLASSIFICATION_CORRECT, Permission.DEFECT_CREATE
SCHEDULE, EXECUTE, REQUIREMENT = (
    Permission.TESTPLAN_SCHEDULE, Permission.TESTPLAN_EXECUTE, Permission.REQUIREMENT_WRITE,
)
#: Per role: the permissions it holds that some route or service asks for.
#: ``defect.create`` counts only with ``testplan.execute`` (raised from a failed result), and
#: ``classification.correct`` only for a person whose own role is a QA engineer already.
OPENS_TODAY = {
    UserRole.RELEASE_MANAGER: {ANALYSIS, SCHEDULE, DEFECT},
    UserRole.PROJECT_MANAGER: {SCHEDULE},
    UserRole.PRODUCT_MANAGER: {SCHEDULE, EXECUTE, REQUIREMENT, DEFECT},
    UserRole.DEVELOPER: {ANALYSIS, CORRECT, DEFECT},
}
READING = {Permission.PROJECT_READ, Permission.REQUIREMENT_READ, Permission.AI_CHAT}
#: Asked for on a device's sign-in, not on a person's role (``agent_principal_service``).
NOT_BY_ROLE = {Permission.RUN_INGEST, Permission.AGENT_MANAGE}


def _checked() -> set[Permission]:
    names: set[str] = set()
    for folder in ("routers", "services"):
        for path in (ROOT / "backend" / "app" / folder).rglob("*.py"):
            names |= set(re.findall(r"\bPermission\.([A-Z_]+)\b", path.read_text(encoding="utf-8")))
    return {Permission[name] for name in names if name in Permission.__members__}


@pytest.mark.parametrize("role", list(OPENS_TODAY), ids=lambda role: role.value)
def test_the_permissions_a_job_role_can_use_today_are_the_described_ones(role):
    held = {p for p in ROLE_PERMISSIONS[role] if (role, p) not in ROLE_PERMISSION_CONDITIONS}
    assert (held & _checked()) - READING - NOT_BY_ROLE == OPENS_TODAY[role]


def test_the_descriptions_promise_nothing_else():
    source = (ROOT / "frontend/src/content/roles.ts").read_text(encoding="utf-8")
    for role in OPENS_TODAY:
        line = re.search(rf"{role.value}: \{{.*?description: '([^']*)'", source, re.S)
        assert line, role
        text = line[1]
        assert not re.search(r"sign-off|go / no-go|phase dates|risks|quarantine|acceptance|status reports", text, re.I), text
        for guide in ("frontend/src/content/guide/roles.md", "user-guide/administration.md"):
            assert text.rstrip(".") in (ROOT / guide).read_text(encoding="utf-8"), f"{guide}: {role.value}"
