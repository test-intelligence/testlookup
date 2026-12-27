"""Validate model data separately from authored metadata, then stage drafts atomically."""

from datetime import datetime, timezone
from uuid import uuid4
from pydantic import BaseModel, Field, ValidationError, ConfigDict
from app.core.agent_principals import is_draft_author
from app.models.postgres import GenerationBatch, ManagedTestCase
from app.models.schemas import ManagedTestCaseCreate, ConfirmedRequirements
from app.services.test_case_lifecycle_service import stage_test_case_snapshot
from app.services.test_management_audit_service import audit_event
from app.services.rag_redaction_service import redact_prompt
from app.services.llm_json_parser import parse_llm_json

INVALID = (
    "The model returned an unreadable answer. Try again with a clearer description."
)
UNAVAILABLE = "The model is unavailable. Check the AI settings and try again."
UNPRICED = "Generation stopped. Configure a verified price for this model or choose a local model."
TIMEOUT = "The model took too long. Shorten the description and try again."
LONG = "This text is too long for the model. Shorten the description or answers."
EMPTY = "The model returned no draft cases. Add more detail and try again."
SAVE = "Could not save the draft cases. Check your project and try again."
ALREADY_CHECKED = "A check for this batch is already running or complete."
CHANGED = "The drafts changed during review. Check the current cases before trying again."
SAFE_ERRORS = {CHANGED, ALREADY_CHECKED, INVALID, UNAVAILABLE, UNPRICED, TIMEOUT, LONG, EMPTY, SAVE}


class AICasesNotBuilt(RuntimeError):
    """Only fixed messages may be returned by the status endpoint."""


class Extracted(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    ears: str = Field(min_length=1, max_length=600)
    source: str = Field(default="", max_length=600)
    ambiguity: str = Field(default="", max_length=400)
    blocking_ambiguity: str = Field(default="", max_length=400)


class Extraction(BaseModel):
    requirements: list[Extracted] = Field(max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=12)


def parsed(raw):
    if isinstance(raw, str):
        raw, err = parse_llm_json(raw, context="case generation")
        if err:
            raise AICasesNotBuilt(INVALID)
    if not isinstance(raw, dict):
        raise AICasesNotBuilt(INVALID)
    if raw.get("error_code") == "model_unavailable":
        raise AICasesNotBuilt(UNAVAILABLE)
    if raw.get("error"):
        raise AICasesNotBuilt(INVALID)
    return raw


def extraction(raw, text) -> dict:
    try:
        result = Extraction.model_validate(parsed(raw))
    except ValidationError:
        raise AICasesNotBuilt(INVALID) from None
    safe = redact_prompt(text)[0]
    rows = []
    for i, r in enumerate(result.requirements, 1):
        fields = {k: redact_prompt(v)[0] for k, v in r.model_dump().items()}
        rows.append(
            dict(**fields, id=f"R{i}", source_found=bool(r.source and r.source in safe))
        )
    if any(not q.strip() or len(q) > 400 for q in result.open_questions):
        raise AICasesNotBuilt(INVALID)
    return dict(
        requirements=rows,
        open_questions=[redact_prompt(q)[0] for q in result.open_questions],
    )


def safe_confirmation(data, text):
    if not data:
        return None
    safe = redact_prompt(text)[0]
    config = ConfirmedRequirements.model_validate(data).model_dump()
    for row in config["items"] + config["questions"]:
        for k, v in row.items():
            if isinstance(v, str):
                row[k] = redact_prompt(v)[0]
    for row in config["items"]:
        row["source_found"] = bool(row["source"] and row["source"] in safe)
    return config


FIELDS = {
    "description",
    "objective",
    "preconditions",
    "steps",
    "expected_result",
    "test_data",
    "feature_area",
    "tags",
    "test_type",
    "priority",
    "severity",
    "estimated_duration_minutes",
}


def content(data, pid, *, require_checks=False):
    fields = {k: data[k] for k in FIELDS if k in data}
    checks = data.get("verification", [])
    if not isinstance(checks, list) or not all(isinstance(v, str) for v in checks):
        raise AICasesNotBuilt(INVALID)
    checks = [v.strip() for v in checks if v.strip()]
    if require_checks and not checks:
        raise AICasesNotBuilt(INVALID)
    if checks:
        expected = data.get("expected_result") or ""
        if not isinstance(expected, str):
            raise AICasesNotBuilt(INVALID)
        fields["expected_result"] = (
            expected + "\n\nMust check:\n" + "\n".join(checks)
        ).strip()
    fields["description"] = fields.get("description") or fields.get("objective")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise AICasesNotBuilt(INVALID)
    try:
        validated = ManagedTestCaseCreate(project_id=pid, title=title.strip(), **fields)
    except ValidationError:
        raise AICasesNotBuilt(INVALID) from None
    return validated.model_dump(include=FIELDS | {"title"})


async def stage_generated_case(db, batch, user, fields):
    from app.services import pr_draft_author

    if not fields.keys() <= FIELDS | {"title"}:
        raise AICasesNotBuilt(INVALID)
    if is_draft_author(user) or getattr(batch, "generation_mode", None) == pr_draft_author.MODE:
        await pr_draft_author.require_batch_author(db, batch, user)
    case = ManagedTestCase(
        **fields,
        project_id=batch.project_id,
        author_id=user.id,
        status="draft",
        version=1,
        ai_generated=True,
        generation_batch_id=batch.id,
        pr_draft_decision="pending" if is_draft_author(user) else None,
        ai_generation_prompt=batch.prompt_text,
    )
    db.add(case)
    await db.flush()
    stage_test_case_snapshot(
        db,
        case,
        actor_id=user.id,
        source="ai",
        change_type="created",
        change_summary="AI generated",
        changed_fields=[*fields, "status"],
        requirement_links=[],
    )
    await audit_event(
        db,
        "test_case",
        case.id,
        batch.project_id,
        "ai_generated",
        user,
        details=f"Created by generation batch {batch.id}",
    )
    return case


def prepare(raw, pid, confirmed):
    result = parsed(raw)
    cases = result.get("test_cases")
    if cases == []:
        raise AICasesNotBuilt(EMPTY)
    if not isinstance(cases, list) or len(cases) > 30:
        raise AICasesNotBuilt(INVALID)
    valid = {r["id"] for r in confirmed["items"]} if confirmed else set()
    output = []
    for row in cases:
        if not isinstance(row, dict):
            raise AICasesNotBuilt(INVALID)
        refs = row.get("requirement_refs", [])
        if not isinstance(refs, list) or not all(isinstance(v, str) for v in refs):
            raise AICasesNotBuilt(INVALID)
        output.append(
            {
                **content(row, pid, require_checks=bool(confirmed)),
                "requirement_refs": list(dict.fromkeys(r for r in refs if r in valid)),
            }
        )
    return output


async def save(db, pid, actor, text, cases, confirmed):
    safe, redacted = redact_prompt(text)
    batch = GenerationBatch(
        id=uuid4(),
        project_id=pid,
        created_by_id=actor.id,
        prompt_text=safe,
        prompt_redacted=redacted,
        generation_mode="raw",
        cases_generated=len(cases),
        status="complete",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(batch)
    await db.flush()
    links = {}
    for data in cases:
        case = await stage_generated_case(
            db, batch, actor, {k: v for k, v in data.items() if k != "requirement_refs"}
        )
        links[str(case.id)] = data["requirement_refs"]
    batch.generation_config = {"confirmed": confirmed, "case_requirements": links}
    return dict(
        saved=len(links),
        batch_id=str(batch.id),
        generation_mode="raw",
        test_cases=cases,
        created_ids=list(links),
        citations=[],
        coverage_summary=None,
        gaps_noted=[],
        confirmed=confirmed,
    )
