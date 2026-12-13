"""Bounded project context shared by run and Trends emails."""
from __future__ import annotations

from typing import Any

from app.models.postgres import Project
from app.services.redaction_service import redact_log_message


def project_email_facts(project: Project) -> dict[str, Any]:
    description = " ".join(redact_log_message(project.description or "").split())
    return {
        "id": str(project.id),
        "name": project.name,
        "slug": project.slug,
        "description": description[:499] + "…" if len(description) > 500 else description,
        "status": "Active" if project.is_active else "Archived",
        "start": project.start_date.date().isoformat() if project.start_date else None,
        "end": project.end_date.date().isoformat() if project.end_date else None,
    }


def project_detail_rows(project: dict) -> list[tuple[str, str]]:
    fields = (("Project key", "slug"), ("Description", "description"), ("Project status", "status"),
              ("Project start", "start"), ("Project end", "end"))
    return [(label, project[key]) for label, key in fields if project.get(key)]
