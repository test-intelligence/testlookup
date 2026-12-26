"""Read a bounded selection of project sources for pull request drafting."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import replace
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import load_only

from app.core.config import settings
from app.core.test_library_vocab import RETIRED_STATES, normalize_requirement_key
from app.models.postgres import (
    CanonicalTestCase,
    ChangeRequestSettings,
    GitHubIntegration,
    KnowledgeChunk,
    KnowledgeSource,
    ManagedTestCase,
    TestCaseRequirementLink,
    User,
)
from app.services import (
    change_snapshots,
    defect_jira_service,
    feature_flags,
    duplicate_detection_service,
    github_webhook_auth,
    pr_draft_author,
    requirement_traceability_service,
)
from app.services.change_source import (
    FetchedChange,
    excluded_path,
    github_repository,
    ignored_source_path,
)
from app.services.connectors.base import ConnectorFetchError
from app.services.connectors.jira_connector import JiraKnowledgeConnector
from app.services.rag_redaction_service import redact_chunk_text
from app.services.pr_draft_context import (
    DraftContext,
    Omission,
    Piece,
    build_context,
    issue_keys,
)

_MAX_TICKETS = 4
_LIMIT = 12


def _terms(fetched: FetchedChange) -> list[str]:
    paths = [
        item.path.rsplit("/", 1)[-1].split(".")[0]
        for item in fetched.files
        if not item.omitted and not ignored_source_path(item.path)
    ]
    tokens = re.findall(
        r"[a-z]{4,40}", " ".join([*paths, fetched.change.title]).lower()
    )
    return [
        v
        for v in dict.fromkeys(tokens)
        if v
        not in {
            "test",
            "tests",
            "spec",
            "update",
            "change",
            "changes",
            "from",
            "with",
            "this",
            "that",
            "when",
            "into",
            "index",
            "main",
            "service",
            "component",
        }
    ][:8]


async def _project_material(
    db: AsyncSession,
    project_id: UUID,
    fetched: FetchedChange,
    keys: tuple[str, ...],
    author: User,
) -> tuple[list[Piece], list[Omission]]:
    """Titles for nearby cases, live requirements and active source previews.

    Always scope both sides of a join. Omit confidential/restricted sources
    and stale Jira mirrors. Current tickets are read through the connector only.
    """
    items: list[Piece] = []
    omissions: list[Omission] = []
    terms = _terms(fetched)
    normalized = [normalize_requirement_key(k) for k in keys]
    if not normalized and not terms:
        return items, omissions

    def matches(column):
        return [column.icontains(word, autoescape=True) for word in terms]

    def bounded(rows, source):
        if len(rows) > _LIMIT:
            omissions.append(Omission(source, "result limit"))
        return rows[:_LIMIT]

    M, L = ManagedTestCase, TestCaseRequirementLink
    linked = []
    if normalized and await requirement_traceability_service.traceability_enabled(
        db, project_id=project_id, user=author
    ):
        states, _ = await requirement_traceability_service.requirement_states(
            db, project_id
        )
        result = await db.execute(
            select(L.id, L.requirement_key_norm, L.requirement_title, M.id)
            .join(M, M.id == L.test_case_id)
            .where(
                M.project_id == project_id,
                L.project_id == project_id,
                M.status.notin_(RETIRED_STATES),
                L.requirement_key_norm.in_(normalized),
            )
            .order_by(L.requirement_key_norm, L.id)
            .limit(_LIMIT + 1)
        )
        for link_id, key, title, case_id in bounded(result.all(), "requirements"):
            linked.append(case_id)
            if title and key in states:
                items.append(Piece("requirement", str(link_id), f"{key} {title}"))

    if await feature_flags.is_enabled(
        "knowledge_rag", db=db, project_id=project_id, user=author, fresh=True
    ):
        K, S = KnowledgeChunk, KnowledgeSource
        chunks = await db.execute(
            select(K.id, K.chunk_text_preview, S.classification)
            .join(S, S.id == K.source_id)
            .where(
                K.project_id == project_id,
                S.project_id == project_id,
                K.is_active.is_(True),
                S.is_archived.is_(False),
                S.sync_status == "synced",
                S.classification.in_(("public", "internal")),
                S.source_type.notin_(("jira_issue", "jira_epic")),
                K.chunk_text_preview.is_not(None),
                or_(
                    K.requirement_id.in_(keys),
                    *matches(K.section_heading),
                    *matches(S.title),
                ),
            )
            .order_by(
                K.requirement_id.in_(keys).desc(), K.source_id, K.chunk_index, K.id
            )
            .limit(_LIMIT + 1)
        )
        for chunk_id, text, classification in bounded(chunks.all(), "knowledge"):
            if text:
                items.append(
                    Piece(
                        "knowledge",
                        str(chunk_id),
                        redact_chunk_text(text, classification),
                    )
                )

    # Pending PR work is not established coverage. In particular a model
    # should not suppress its own replacement based on an earlier draft.
    cases = await db.scalars(
        select(M)
        .options(load_only(M.id, M.title, M.objective, M.expected_result, M.steps))
        .where(
            M.project_id == project_id,
            M.status.notin_(RETIRED_STATES),
            M.pr_draft_decision.is_distinct_from("pending"),
            or_(M.id.in_(linked), *matches(M.feature_area), *matches(M.title)),
        )
        .order_by(M.id.in_(linked).desc(), M.id)
        .limit(_LIMIT + 1)
    )
    seen = set()
    for case in bounded(cases.all(), "existing cases"):
        fingerprint = duplicate_detection_service.compute_dup_fingerprint(case)
        if fingerprint not in seen:
            seen.add(fingerprint)
            items.append(Piece("case", str(case.id), case.title))

    if terms:
        C = CanonicalTestCase
        tests = await db.execute(
            select(C.id, C.test_name)
            .where(
                C.project_id == project_id,
                C.status == "active",
                C.managed_test_case_id.is_(None),
                or_(*matches(C.test_name), *matches(C.class_name)),
            )
            .order_by(C.id)
            .limit(_LIMIT + 1)
        )
        for test_id, name in bounded(tests.all(), "nearby tests"):
            items.append(Piece("test", str(test_id), name))
    return items, omissions


async def _tickets(
    connector: JiraKnowledgeConnector,
    project_key: str,
    keys: tuple[str, ...],
) -> tuple[list[Piece], list[Omission]]:
    items = []
    omitted = []
    for key in keys:
        if settings.AI_OFFLINE_MODE:
            omitted.append(Omission(key, "offline"))
            continue
        try:
            async with asyncio.timeout(12):
                result = await connector.fetch_content(
                    "", external_id=key, jira_project_key=project_key
                )
        except (
            ConnectorFetchError,
            TimeoutError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ):
            omitted.append(Omission(key, "ticket unavailable"))
            continue
        if len(result.raw_text) > 65_536:
            omitted.append(Omission(key, "ticket limit"))
            continue
        items.append(Piece("ticket", key, result.raw_text))
    return items, omitted


def generation_digest(
    context: DraftContext, policy: ChangeRequestSettings, author: User
) -> str:
    """Bind human-readable evidence as well as the neutralised model payload.

    Recompute from current permissions before each call and before persistence.
    A change of sponsor, integration or exclusions requires fresh collection.
    """
    data = [
        str(policy.project_id),
        str(policy.sponsor_id),
        str(author.id),
        policy.target_hash,
        policy.max_cases,
        policy.excluded_paths,
        policy.excluded_bots,
        context.payload,
        [
            [key, piece.kind, piece.source, piece.first, piece.text]
            for key, piece in context.items.items()
        ],
    ]
    return hashlib.sha256(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


async def _check_binding(
    db: AsyncSession, project_id: UUID, fetched: FetchedChange
) -> ChangeRequestSettings:
    """The author lookup has locked the integration and the settings row."""
    settings_row = await db.get(ChangeRequestSettings, project_id)
    integration = await db.scalar(
        select(GitHubIntegration).filter_by(project_id=project_id)
    )
    # A CI manifest is only a build report. Even a matching repository,
    # number and commit cannot inherit a GitHub project's generation consent.
    if not settings_row or not integration or fetched.change.provider != "github":
        raise change_snapshots.StaleSnapshot
    repo = github_repository(f"{integration.repo_owner}/{integration.repo_name}")
    root = github_webhook_auth.web_origin(integration.api_base_url)
    if (
        repo != fetched.change.repository
        or fetched.change.url.lower() != f"{root}/{repo}/pull/{fetched.change.number}"
    ):
        raise change_snapshots.StaleSnapshot
    if (fetched.change.author_login or "").lower() in settings_row.excluded_bots:
        raise change_snapshots.StaleSnapshot
    patterns = tuple(settings_row.excluded_paths)
    if any(
        not item.omitted and excluded_path(item.path, patterns)
        for item in fetched.files
    ):
        raise change_snapshots.StaleSnapshot
    return settings_row


async def collect_context(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    fetched: FetchedChange,
    *,
    byte_budget: int,
) -> DraftContext:
    """Revalidate the author, observation and Jira scope on both sides of HTTP."""
    if byte_budget <= 0:
        raise ValueError("No model input capacity remains")
    async with sessions.begin() as db:
        author = await pr_draft_author.resolve_author(db, project_id)
        await _check_binding(db, project_id, fetched)
        await change_snapshots.check_context(
            db, project_id, snapshot_id, revision, fetched
        )
        config = await defect_jira_service.resolve_jira_config(db)
        scope = await defect_jira_service.jira_key_scope(
            db, project_id, None, cfg=config
        )
        candidates = issue_keys(fetched)
        allowed = tuple(
            key
            for key in candidates
            if scope.project_key and scope.refusal(key) is None
        )
        keys = allowed[:_MAX_TICKETS]
        connector = (
            JiraKnowledgeConnector(config) if keys and config.get("enabled") else None
        )
        author_id = author.id
    tickets: list[Piece] = []
    omitted: list[Omission] = []
    if len(allowed) < len(candidates):
        omitted.append(Omission("tickets", "outside project scope"))
    if len(keys) < len(allowed):
        omitted.append(Omission("tickets", "ticket limit"))
    if keys and not connector:
        omitted.append(Omission("tickets", "Jira disabled"))
    if connector and scope.project_key:
        tickets, gaps = await _tickets(connector, scope.project_key, keys)
        omitted.extend(gaps)
    async with sessions.begin() as db:
        current = await pr_draft_author.resolve_author(db, project_id)
        policy = await _check_binding(db, project_id, fetched)
        row = await change_snapshots.check_context(
            db, project_id, snapshot_id, revision, fetched
        )
        current_config = await defect_jira_service.resolve_jira_config(db)
        current_scope = await defect_jira_service.jira_key_scope(
            db, project_id, None, cfg=current_config
        )
        if (
            current.id != author_id
            or scope.project_key != current_scope.project_key
            or (connector and config != current_config)
        ):
            raise change_snapshots.StaleSnapshot
        local, gaps = await _project_material(db, project_id, fetched, keys, current)
        context = build_context(
            fetched,
            byte_budget=byte_budget,
            related=tuple(tickets + local),
            omitted=tuple(omitted + gaps),
        )
        context = replace(context, digest=generation_digest(context, policy, current))
        row.context_hash = context.digest
    return context
