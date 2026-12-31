"""The roles guides show the permission catalogue exactly as the code defines it (enterprise roles).

The in-app guide page ``frontend/src/content/guide/roles.md`` is the main source for
what each role can do. It carries a generated table between
``<!-- permission-table:start -->`` and ``<!-- permission-table:end -->``: every
permission in ``app.core.permissions``, grouped by area, with what each of the ten
roles holds (outright, or only under a condition) and how far an AI agent may ever
hold it. A permission added, removed or moved to another role fails here until the
guide is regenerated, so the docs cannot drift from the code:

    python -m tests.regression.test_roles_guide_matches_the_catalogue   (from backend/)

The operator guide ``user-guide/roles-and-permissions.md`` no longer holds a second copy
of the table (one home per subject): it links to the in-app page's reference, and
``test_the_operator_guide_links_to_the_one_table`` keeps it that way.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.permissions import (
    LADDER,
    PERMISSION_SPECS,
    ROLE_PERMISSION_CONDITIONS,
    ROLE_PERMISSIONS,
    AgentCeiling,
    Permission,
)
from app.models.postgres import UserRole

pytestmark = pytest.mark.regression

ROOT = Path(__file__).resolve().parents[3]
GUIDES = (
    ROOT / "frontend" / "src" / "content" / "guide" / "roles.md",
)
#: The operator guide: no table of its own, a link to the one above.
OPERATOR_GUIDE = ROOT / "user-guide" / "roles-and-permissions.md"
OPERATOR_LINK = "../frontend/src/content/guide/roles.md#permission-reference"
START, END = "<!-- permission-table:start -->", "<!-- permission-table:end -->"

#: Every permission's area, in the order the table shows them. A new permission must be placed here.
AREAS: dict[str, tuple[Permission, ...]] = {
    "Reading and AI": (Permission.PROJECT_READ, Permission.REQUIREMENT_READ, Permission.AI_CHAT),
    "Results, triage and quarantine": (
        Permission.RUN_INGEST, Permission.RUN_DELETE, Permission.ANALYSIS_TRIGGER,
        Permission.FAILURE_TRIAGE_ASSIGNED, Permission.FAILURE_TRIAGE_ANY, Permission.CLASSIFICATION_CORRECT,
        Permission.DEFECT_CREATE, Permission.QUARANTINE_PROPOSE, Permission.QUARANTINE_DECIDE,
    ),
    "Tests and plans": (
        Permission.PR_DRAFT_REQUEST, Permission.TESTCASE_WRITE, Permission.TESTCASE_REVIEW, Permission.TESTCASE_APPROVE,
        Permission.TESTPLAN_WRITE, Permission.TESTPLAN_SCHEDULE, Permission.TESTPLAN_EXECUTE,
        Permission.OWNERSHIP_MANAGE, Permission.TAXONOMY_MANAGE,
    ),
    "Requirements and acceptance": (
        Permission.REQUIREMENT_WRITE, Permission.REQUIREMENT_LINK, Permission.UAT_MANAGE,
        Permission.ACCEPTANCE_SIGNOFF,
    ),
    "Risks": (Permission.RISK_WRITE, Permission.RISK_ACCEPT),
    "Releases and reports": (
        Permission.RELEASE_WRITE, Permission.RELEASE_SCHEDULE, Permission.RELEASE_GATE_EVALUATE,
        Permission.RELEASE_CHECKLIST_MANAGE, Permission.RELEASE_SIGNOFF, Permission.RELEASE_DECIDE,
        Permission.RELEASE_OVERRIDE_REQUEST, Permission.RELEASE_OVERRIDE_APPROVE, Permission.RELEASE_CALENDAR_MANAGE,
        Permission.RELEASE_DELETE, Permission.GATE_POLICY_WRITE, Permission.GATE_POLICY_PUBLISH,
        Permission.REPORT_PUBLISH,
    ),
    "Administration": (
        Permission.AUDIT_READ_PROJECT, Permission.PROJECT_SETTINGS, Permission.MEMBER_MANAGE,
        Permission.APIKEY_CREATE_OWN, Permission.AGENT_PROPOSAL_APPROVE, Permission.AGENT_MANAGE,
        Permission.INSTANCE_ADMIN,
    ),
}

#: Column order and headings: the five ranks, then the job roles, then the agent.
COLUMNS: tuple[tuple[UserRole, str], ...] = (
    (UserRole.VIEWER, "Viewer"),
    (UserRole.TESTER, "Tester"),
    (UserRole.QA_ENGINEER, "QA eng."),
    (UserRole.QA_LEAD, "QA lead"),
    (UserRole.ADMIN, "Admin"),
    (UserRole.RELEASE_MANAGER, "Release mgr"),
    (UserRole.PROJECT_MANAGER, "Project mgr"),
    (UserRole.PRODUCT_MANAGER, "Product mgr"),
    (UserRole.DEVELOPER, "Developer"),
)

#: A conditional grant's footnote, by condition name.
CONDITION_NOTES: dict[str, str] = {
    "owns_failure": "only for failures in tests they own",
    "own_domain_proposal": "only for proposals in their own area",
    "listed_in_signoff_matrix": "only where they are a required signer",
}

#: What the agent column says for each ceiling.
AGENT_CELL: dict[AgentCeiling, str] = {
    AgentCeiling.YES: "if granted",
    AgentCeiling.PROPOSE: "if granted (proposal)",
    AgentCeiling.DRAFT: "if granted (draft)",
    AgentCeiling.NO: "never",
    AgentCeiling.NEVER: "never",
}


def _cell(role: UserRole, permission: Permission) -> str:
    if permission not in ROLE_PERMISSIONS[role]:
        return ""
    condition = ROLE_PERMISSION_CONDITIONS.get((role, permission))
    return f"◐ {_footnote_mark(condition)}" if condition else "✓"


def _footnote_mark(condition: str) -> str:
    return "¹²³⁴⁵⁶"[list(CONDITION_NOTES).index(condition)]


def _agent_cell(permission: Permission) -> str:
    if permission in ROLE_PERMISSIONS[UserRole.AGENT]:
        return "✓"
    return AGENT_CELL[PERMISSION_SPECS[permission].agent_ceiling]


def render_permission_table() -> str:
    headers = ["Permission", "Allows", *(label for _, label in COLUMNS), "AI agent"]
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for area, permissions in AREAS.items():
        lines.append("| **" + area + "** |" + " |" * (len(headers) - 1))
        for permission in permissions:
            spec = PERMISSION_SPECS[permission]
            cells = [f"`{permission.value}`", spec.description, *(_cell(role, permission) for role, _ in COLUMNS),
                     _agent_cell(permission)]
            lines.append("| " + " | ".join(cells) + " |")
    notes = [f"{_footnote_mark(name)} {text}." for name, text in CONDITION_NOTES.items()]
    return "\n".join(lines) + "\n\n" + " ".join(notes)


_BLOCK = re.compile(re.escape(START) + r"\n(?:(.*?)\n)?" + re.escape(END), re.S)


def _block(text: str) -> str | None:
    """The generated block's text ("" for a fresh, empty pair of markers), or None without markers."""
    match = _BLOCK.search(text)
    return (match.group(1) or "") if match else None


def test_every_permission_has_an_area_once():
    placed = [p for permissions in AREAS.values() for p in permissions]
    assert sorted(placed, key=str) == sorted(Permission, key=str)
    assert len(placed) == len(set(placed))


def test_every_condition_has_a_footnote():
    assert set(ROLE_PERMISSION_CONDITIONS.values()) <= set(CONDITION_NOTES)


def test_the_ladder_columns_follow_the_ladder():
    assert [role for role, _ in COLUMNS][: len(LADDER)] == list(LADDER)
    assert {role for role, _ in COLUMNS} | {UserRole.AGENT} == set(UserRole)


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: p.name)
def test_the_guide_table_is_the_catalogue(guide):
    block = _block(guide.read_text(encoding="utf-8"))
    assert block is not None, f"{guide}: no {START} ... {END} block"
    assert block == render_permission_table(), (
        f"{guide.relative_to(ROOT)} is out of date with app/core/permissions.py; regenerate it: "
        "python -m tests.regression.test_roles_guide_matches_the_catalogue (from backend/)"
    )


def test_the_operator_guide_links_to_the_one_table():
    text = OPERATOR_GUIDE.read_text(encoding="utf-8")
    assert _block(text) is None and "| `project.read` |" not in text, (
        f"{OPERATOR_GUIDE.relative_to(ROOT)} holds a second copy of the permission table; "
        "keep the table in the in-app guide and link to it"
    )
    assert OPERATOR_LINK in text, f"{OPERATOR_GUIDE.relative_to(ROOT)} must link to {OPERATOR_LINK}"


def main() -> None:
    table = render_permission_table()
    for guide in GUIDES:
        text = guide.read_text(encoding="utf-8")
        if _block(text) is None:
            raise SystemExit(f"{guide}: add the {START} / {END} markers first")
        updated = _BLOCK.sub(lambda _: f"{START}\n{table}\n{END}", text, count=1)
        guide.write_text(updated, encoding="utf-8", newline="")
        print("wrote", guide)


if __name__ == "__main__":
    main()
