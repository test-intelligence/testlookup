"""Unmounted research handler. Attach only behind research_app's grant and egress checks."""

import asyncio
import json
from datetime import datetime, timezone
from uuid import UUID

from app.core import credential_context as ctx
from app.core.assistant_access import ReadScope
from app.core.search_vocab import MAX_QUERY_CHARS
from app.models.postgres import Project, TestCase, TestRun
from app.services import global_search_service as service
from app.services.assistant_grants import Denied
from app.services.search_query_parser import parse_query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

KINDS = frozenset({"test_run", "test_case"})


def _parse(query):
    if type(query) is not str or not 1 <= len(query) <= MAX_QUERY_CHARS or any(ord(c) < 32 for c in query):
        raise Denied
    parsed = parse_query(query.strip(), now=datetime.now(timezone.utc))
    kinds = parsed.types or KINDS
    if (
        not (parsed.text.strip() or parsed.filters)
        or parsed.releases
        or not kinds <= KINDS
        or any(token.reason != "unknown_key" for token in parsed.ignored)
        or any(service.unsupported_keys(kind, parsed) for kind in kinds)
    ):
        raise Denied
    return parsed, kinds


def _ids(response, project, kinds):
    if (
        response.get("counts_are_exact") is not True
        or response.get("result_status") != "complete"
        or response.get("failed_entity_types") != []
        or type(response.get("items")) is not list
        or type(response.get("total")) is not int
        or not len(response["items"]) == response["total"] <= 20
    ):
        raise OSError("incomplete search")
    hits = []
    for row in response["items"]:
        kind = row["entity_type"]
        if kind not in kinds or row["project_id"] != str(project):
            raise Denied
        raw = row["entity_id"]
        if type(raw) is not str:
            raise Denied
        uid = UUID(raw)
        if not uid.int or str(uid) != raw or (kind, uid) in hits:
            raise Denied
        hits.append((kind, uid))
    return hits


async def _project(db, project, hits):
    # Load only the permitted fields again through the scoped parent join.
    results = {}
    for kind in KINDS:
        ids = [uid for k, uid in hits if k == kind]
        if not ids:
            continue
        if kind == "test_run":
            statement = select(TestRun.id, TestRun.passed_tests, TestRun.total_tests).where(
                TestRun.id.in_(ids)
            )
        else:
            statement = (
                select(TestCase.id, TestCase.test_run_id, TestCase.status)
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(TestCase.id.in_(ids))
            )
        statement = statement.join(Project, Project.id == TestRun.project_id).where(
            TestRun.project_id == project, Project.is_active.is_(True)
        )
        for uid, left, right in await db.execute(statement):
            if kind == "test_run":
                if type(left) is not int or type(right) is not int or not 0 <= left <= right <= 10**9:
                    raise Denied
                run, execution, passed, total = uid, None, left, right
            else:
                if right not in ("PASSED", "FAILED"):
                    raise Denied
                run, execution, passed, total = left, str(uid), int(right == "PASSED"), 1
            results[kind, uid] = {
                "project_id": str(project),
                "run": str(run),
                "execution": execution,
                "passed": passed,
                "total": total,
            }
    if set(results) != set(hits):
        raise Denied
    return [results[hit] for hit in hits]


def scoped_search(engine):
    async def search(scope, query):
        if (
            type(scope) is not ReadScope
            or scope.action != "search"
            or not isinstance(scope.project_id, UUID)
            or not scope.project_id.int
            or ctx.current() != (ctx.KIND_DELEGATED, scope.grant_id)
            or (ctx.REQUEST_PRINCIPAL_CTX.get() or {}).get("user_id") != str(scope.user_id)
        ):
            raise Denied
        parsed, kinds = _parse(query)
        project = UUID(bytes=scope.project_id.bytes)
        async with asyncio.timeout(4), AsyncSession(engine, autoflush=False) as db, db.begin():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            await db.execute(text("SET LOCAL statement_timeout='2000ms'"))
            # Deliberately call the read service. Only the normal router records history.
            response = await service.global_search(
                db,
                query.strip(),
                project_id=str(project),
                allowed_project_ids={project},
                entity_types=set(kinds),
                page=1,
                size=20,
                parsed=parsed,
                require_complete_samples=True,
            )
            items = await _project(db, project, _ids(response, project, kinds))
        return json.dumps({"items": items}, separators=(",", ":")).encode()

    return search
