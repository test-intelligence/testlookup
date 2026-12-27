"""The erasure's Postgres phase against a real (in-memory SQLite) database.

``tests/integration/test_subject_erasure_postgres.py`` is the full proof on
PostgreSQL (skipped without ``TESTLOOKUP_POSTGRES_TEST_DSN``). This module runs
the same phase in the unit suite: ``run_postgres_phase`` with its A-list deletes
(``_delete_location``), its value rewrites (``_rewrite_values`` /
``_rewrite_rows``), the retrain-key rewrite and the user row
(``_pseudonymise_row``). It asserts:

* every row that held the subject's username, e-mail or name is deleted or
  rewritten, column by column, to the pseudonym / "Erased user";
* every other row of every touched table is byte-identical, including rows that
  only LOOK like the subject (``@alice2``, ``x@alice.com``, ``alice2@…``);
* the pseudonym is derived from the id, so a re-run reuses it and changes nothing;
* the ``ml:retrain:*`` keys are rewritten on the OLD username only, keeping TTLs.

The schema is every ``Base.metadata`` table re-declared loosely (columns only:
no CHECK / FK / index / server default, JSONB as JSON). Statements compile
against the real ``Base`` tables. One seam is mocked:
``token_revocation.revoke_all_user_tokens``, whose cutoff UPSERT is PostgreSQL
SQL on a non-ORM table (it has its own tests); it is asserted to be called.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Column, MetaData, Table, insert, select, text, update
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import token_revocation
from app.models.postgres import Base, SubjectRightsJob, User
from app.services import subject_erasure_service as erasure
from app.services.ml.training_job import LAST_RUN_KEY, LOCK_KEY
from app.services.subject_data_inventory import INVENTORY
from app.services.subject_rights_job_service import KIND_ERASURE, KIND_EXPORT
from app.services.subject_rights_vocab import ERASED_DISPLAY, ERASED_HASH_MARKER

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
EARLIER = datetime(2026, 11, 1, 8, 30)


def _loose_metadata() -> MetaData:
    metadata = MetaData()
    dialect = sqlite.dialect()
    for name, source in Base.metadata.tables.items():
        columns = []
        for column in source.columns:
            kind = column.type
            try:
                kind.compile(dialect=dialect)
            except Exception:  # noqa: BLE001 - JSONB has no SQLite DDL
                kind = sqltypes.JSON()
            columns.append(
                Column(column.name, kind, primary_key=column.primary_key, nullable=True)
            )
        Table(name, metadata, *columns)
    return metadata


@pytest.fixture
async def maker():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(_loose_metadata().create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _t(name: str) -> Any:
    return Base.metadata.tables[name]


class FakeRedis:
    """``get`` / ``set(xx=, keepttl=)`` over a dict; records each ``set``."""

    def __init__(
        self, values: Optional[dict[str, str]] = None, *, set_result: Any = True
    ) -> None:
        self.values = dict(values or {})
        self.sets: list[tuple[str, dict[str, Any]]] = []
        self.set_result = set_result

    async def get(self, key: str) -> Optional[str]:
        return self.values.get(key)

    async def set(self, key: str, value: str, **kwargs: Any) -> Any:
        self.sets.append((key, kwargs))
        if self.set_result and key in self.values:
            self.values[key] = value
        return self.set_result


class BrokenRedis:
    async def get(self, key: str) -> None:
        raise ConnectionError("redis down")


# ── the seeded world ─────────────────────────────────────────────────────────

SUBJECT = uuid.UUID("a1a1a1a1-0000-4000-8000-000000000001")
LOOKALIKE = uuid.UUID("b2b2b2b2-0000-4000-8000-000000000002")  # username "alice2"
CAROL = uuid.UUID("c3c3c3c3-0000-4000-8000-000000000003")
PSEUDONYM = "erased-a1a1a1a1"


class Seed:
    """Inserts rows and remembers which ones the erasure must delete / rewrite."""

    def __init__(self, db) -> None:
        self.db = db
        self.deleted: set[tuple[str, Any]] = set()
        self.rewritten: dict[tuple[str, Any], dict[str, Any]] = {}
        self.kept_with_subject_value: Any = None

    async def add(
        self,
        table: str,
        *,
        gone: bool = False,
        becomes: Optional[dict] = None,
        **values: Any,
    ) -> Any:
        values.setdefault("id", uuid.uuid4())
        await self.db.execute(insert(_t(table)).values(**values))
        if gone:
            self.deleted.add((table, values["id"]))
        if becomes is not None:
            self.rewritten[(table, values["id"])] = becomes
        return values["id"]


TOUCHED = (
    "users",
    "api_keys",
    "refresh_token_records",
    "oauth_grants",
    "oauth_authorization_codes",
    "mfa_recovery_codes",
    "secret_refs",
    "project_members",
    "saved_views",
    "notification_logs",
    "user_invitations",
    "mcp_write_approvals",
    "test_case_comments",
    "webhook_deliveries",
    "agent_pipeline_runs",
    "agent_investigations",
    "project_insights",
    "report_share_links",
)


async def _snapshot(db) -> dict[tuple[str, Any], dict[str, Any]]:
    rows: dict[tuple[str, Any], dict[str, Any]] = {}
    for name in TOUCHED:
        for row in (await db.execute(select(_t(name)))).all():
            rows[(name, row.id)] = dict(row._mapping)
    return rows


async def _seed(db) -> Seed:
    seed = Seed(db)
    add = seed.add
    project, case = uuid.uuid4(), uuid.uuid4()
    for uid, username, email, name in (
        (SUBJECT, "alice", "alice@example.org", "Alice Smith"),
        (LOOKALIKE, "alice2", "alice2@example.org", "Alicia Smithers"),
        (CAROL, "carol", "carol@example.org", "Carol Jones"),
    ):
        await add(
            "users",
            id=uid,
            username=username,
            email=email,
            full_name=name,
            hashed_password="hash-" + username,
            role="QA_ENGINEER",
            is_active=uid != SUBJECT,
            mfa_enabled=uid == SUBJECT,
            mfa_last_used_step=7,
            failed_login_attempts=2,
            avatar_color="#123456",
            last_login_at=EARLIER,
            must_change_password=False,
            created_at=EARLIER,
            updated_at=EARLIER,
        )

    # ── A-list: the subject's rows are deleted, the look-alike's stay ──
    for uid in (SUBJECT, LOOKALIKE):
        mine = uid == SUBJECT
        await add(
            "api_keys",
            gone=mine,
            user_id=uid,
            name="ci",
            key_hash=f"h-{uid}",
            key_hint="qai_",
            scopes=[],
            is_active=True,
        )
        await add(
            "project_members",
            gone=mine,
            user_id=uid,
            project_id=project,
            role="QA_ENGINEER",
        )
        await add(
            "refresh_token_records",
            gone=mine,
            user_id=uid,
            jti_hash=f"j1-{uid}",
            issued_at=EARLIER,
        )
        await add(
            "oauth_grants",
            gone=mine,
            user_id=uid,
            project_id=project,
            client_pk=uuid.uuid4(),
            scopes=["project:read"],
            resource="https://mcp.example.org/mcp",
            client_address="192.0.2.7",
        )
        await add(
            "oauth_authorization_codes",
            gone=mine,
            user_id=uid,
            project_id=project,
            client_pk=uuid.uuid4(),
            code_hash=f"o-{uid}",
            scopes=["project:read"],
        )
        await add("mfa_recovery_codes", gone=mine, user_id=uid, code_hash=f"c-{uid}")
        await add(
            "secret_refs",
            gone=mine,
            scope="user_totp",
            key_name=str(uid),
            provider="local",
            encrypted_value="cipher",
            rotation_status="active",
        )
        await add(
            "saved_views",
            gone=mine,
            user_id=uid,
            name="private",
            page="runs",
            is_shared=False,
        )
        await add(
            "notification_logs",
            gone=mine,
            user_id=uid,
            channel="in_app",
            title="for you",
            body="",
        )
    await add(
        "refresh_token_records",
        gone=True,
        user_id=SUBJECT,
        jti_hash="j2",
        issued_at=EARLIER,
    )
    await add("mfa_recovery_codes", gone=True, user_id=SUBJECT, code_hash="c2")
    await add("mfa_recovery_codes", gone=True, user_id=SUBJECT, code_hash="c3")
    await add(
        "saved_views", user_id=SUBJECT, name="team view", page="runs", is_shared=True
    )  # shared: kept
    await add(
        "secret_refs",
        scope="smtp",
        key_name=str(SUBJECT),
        provider="local",
        encrypted_value="x",
    )  # not TOTP
    await add(
        "user_invitations",
        gone=True,
        email="Alice@Example.org",
        role="QA_ENGINEER",
        token_hash="t1",
    )
    await add(
        "user_invitations",
        gone=True,
        email="old@example.org",
        role="QA_ENGINEER",
        token_hash="t2",
        accepted_user_id=SUBJECT,
    )
    await add(
        "user_invitations",
        email="alice2@example.org",
        role="QA_ENGINEER",
        token_hash="t3",
    )
    # An invitation sent to the subject's address but ACCEPTED by another account is that account's record:
    # ``match_clause`` deletes only unaccepted invitations by e-mail. Kept by design (see the scan below).
    seed.kept_with_subject_value = await add(
        "user_invitations",
        email="alice@example.org",
        role="QA_ENGINEER",
        token_hash="t4",
        accepted_user_id=LOOKALIKE,
    )
    approval = {
        "project_id": project,
        "action": "report.share",
        "arguments": {},
        "argument_digest": "a" * 64,
        "state_digest": "b" * 64,
        "proposer_credential_kind": "api_key",
        "proposer_scope_digest": "c" * 64,
        "status": "pending",
        "expires_at": EARLIER,
    }
    await add("mcp_write_approvals", gone=True, proposed_by_id=SUBJECT, **approval)
    await add(
        "mcp_write_approvals",
        proposed_by_id=LOOKALIKE,
        approved_by_id=CAROL,
        **approval,
    )

    # ── B-list: values rewritten in place ──
    mention = f"@{PSEUDONYM}"
    for content, after in (
        ("ping @alice please", f"ping {mention} please"),
        ("Thanks @ALICE.", f"Thanks {mention}."),
        ("cc @alice2, x@alice.com and @alice.smith", None),
        ("no mention here", None),
    ):
        await add(
            "test_case_comments",
            becomes={"content": after} if after else None,
            test_case_id=case,
            author_id=CAROL,
            content=content,
            comment_type="comment",
            created_at=EARLIER,
            updated_at=EARLIER,
        )
    for title, body, after in (
        (
            "Alice Smith assigned you login",
            "owner: Alice Smith",
            {
                "title": f"{ERASED_DISPLAY} assigned you login",
                "body": f"owner: {ERASED_DISPLAY}",
            },
        ),
        (
            "@alice commented",
            "@alice wrote: hi",
            {"title": f"{mention} commented", "body": f"{mention} wrote: hi"},
        ),
        (
            "alice resolved the failure",
            "",
            {"title": f"{ERASED_DISPLAY} resolved the failure"},
        ),
        ("alice2 commented", "@alice2 wrote: owner: Alicia Smithers", None),
    ):
        await add(
            "notification_logs",
            becomes=after,
            user_id=CAROL,
            channel="in_app",
            title=title,
            body=body,
        )
    for requested_by, after in (
        ("alice", PSEUDONYM),
        ("alice@example.org", PSEUDONYM),
        ("alice2", None),
    ):
        await add(
            "webhook_deliveries",
            becomes={"event_payload": {"requested_by": after, "run": 1}}
            if after
            else None,
            event_type="run.completed",
            event_payload={"requested_by": requested_by, "run": 1},
            status="sent",
        )
    await add(
        "agent_pipeline_runs",
        becomes={"error": f"cancelled: by {PSEUDONYM}"},
        error="cancelled: by alice@example.org",
        status="cancelled",
    )
    await add(
        "agent_pipeline_runs",
        error="cancelled: by alice2@example.org",
        status="cancelled",
    )
    for cancelled_by, after in (
        ("alice", PSEUDONYM),
        ("alice@example.org", PSEUDONYM),
        ("alice2", None),
    ):
        await add(
            "agent_investigations",
            becomes={"cancelled_by": after} if after else None,
            project_id=project,
            cancelled_by=cancelled_by,
            status="cancelled",
        )
    await add(
        "project_insights",
        becomes={"dismissed_by_name": ERASED_DISPLAY},
        project_id=project,
        kind="k",
        dismissed_by_id=SUBJECT,
        dismissed_by_name="Alice Smith",
    )
    await add(
        "project_insights",
        project_id=project,
        kind="k",
        dismissed_by_id=LOOKALIKE,
        dismissed_by_name="Alicia Smithers",
    )
    await add(
        "report_share_links",
        becomes={"created_by_name": ERASED_DISPLAY},
        project_id=project,
        token_hash="s1",
        created_by_id=SUBJECT,
        created_by_name="Alice Smith",
    )
    await add(
        "report_share_links",
        project_id=project,
        token_hash="s2",
        created_by_id=LOOKALIKE,
        created_by_name="Alicia Smithers",
    )
    seed.rewritten[("users", SUBJECT)] = {
        "username": PSEUDONYM,
        "email": f"{PSEUDONYM}@erased.invalid",
        "full_name": ERASED_DISPLAY,
        "hashed_password": ERASED_HASH_MARKER,
        "avatar_color": None,
        "mfa_enabled": False,
        "mfa_last_used_step": None,
        "failed_login_attempts": 0,
        "last_login_at": None,
        "is_active": False,
    }
    return seed


async def _job(db, *, kind: str = KIND_ERASURE) -> uuid.UUID:
    job_id = uuid.uuid4()
    await db.execute(
        insert(_t("subject_rights_jobs")).values(
            id=job_id,
            kind=kind,
            status="running",
            subject_user_id=SUBJECT,
            counts={erasure.LOCKOUT_COUNT_KEY: 4},
        )
    )
    return job_id


@pytest.fixture
def revoke(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(token_revocation, "revoke_all_user_tokens", mock)
    return mock


@pytest.fixture
def retrain_redis(monkeypatch):
    fake = FakeRedis(
        {
            LAST_RUN_KEY: json.dumps({"triggered_by": "user:alice", "status": "ok"}),
            LOCK_KEY: json.dumps({"triggered_by": "user:alice2"}),
        }
    )
    import app.db.redis_client as redis_client

    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    return fake


# ── the Postgres phase ───────────────────────────────────────────────────────


async def test_postgres_phase_erases_the_subject_and_only_the_subject(
    maker, revoke, retrain_redis
):
    async with maker() as db:
        seed = await _seed(db)
        job_id = await _job(db)
        await db.commit()
        before = await _snapshot(db)

        counts = await erasure.run_postgres_phase(db, job_id=job_id, now=NOW)
        await db.commit()
        after = await _snapshot(db)

    assert set(after) <= set(before), "the phase inserted rows"
    for key, row in before.items():
        if key in seed.deleted:
            assert key not in after, key
            continue
        assert key in after, key
        expected = {**row, **seed.rewritten.get(key, {})}
        if key == ("users", SUBJECT):
            assert after[key]["erased_at"] is not None
            expected["erased_at"] = after[key]["erased_at"]
        if (
            key in seed.rewritten
            and key[0] != "test_case_comments"
            and "updated_at" in row
        ):
            # A rewritten row's ``onupdate`` stamp may move; a comment keeps its own (``keep=``).
            expected["updated_at"] = after[key]["updated_at"]
        assert after[key] == expected, key

    # No identifying value of the subject survives in any rewritten or kept row of these tables
    # (the look-alike's own values are allowed: they are another person).
    for key, row in after.items():
        if key == ("user_invitations", seed.kept_with_subject_value):
            continue
        text_of_row = json.dumps(row, default=str)
        assert "Alice Smith" not in text_of_row, key
        assert "alice@example.org" not in text_of_row.lower(), key
        assert '"alice"' not in text_of_row and "@alice " not in text_of_row, key

    revoke.assert_awaited_once()
    assert revoke.await_args.args[0] == SUBJECT
    assert retrain_redis.values[LAST_RUN_KEY] == json.dumps(
        {"triggered_by": f"user:{PSEUDONYM}", "status": "ok"}
    )
    assert retrain_redis.values[LOCK_KEY] == json.dumps({"triggered_by": "user:alice2"})
    assert counts == {
        "assistant_consent.user_id": 0,
        "assistant_oauth_grant.user_id": 0,
        "assistant_identity_link.user_id": 0,
        "api_keys.user_id": 1,
        "refresh_token_records.user_id": 2 + 4,
        "oauth_grants.user_id": 1,
        "oauth_authorization_codes.user_id": 1,
        "mfa_recovery_codes.user_id": 3,
        "secret_refs.key_name": 1,
        "federated_identities.user_id": 0,
        "scim_group_members.user_id": 0,
        "project_members.user_id": 1,
        "notification_preferences.user_id": 0,
        "email_report_preferences.user_id": 0,
        "notification_logs.user_id": 1,
        "digest_subscriptions.user_id": 0,
        "saved_views.user_id": 1,
        "user_ui_dismissals.user_id": 0,
        "chat_sessions.user_id": 0,
        "password_reset_tokens.user_id": 0,
        "mcp_write_approvals.proposed_by_id": 1,
        "mcp_write_approvals.approved_by_id": 0,
        "product_usage_events.user_id": 0,
        "user_invitations.accepted_user_id": 1,
        "user_invitations.email": 1,
        "change_requests.author_login": 0,
        "generation_change_evidence.excerpt": 0,
        "generated_test_files.content": 0,
        "generated_test_jobs.user_id": 0,
        "project_insights.dismissed_by_name": 1,
        "report_share_links.created_by_name": 1,
        "agent_investigations.cancelled_by": 2,
        "agent_pipeline_runs.error": 1,
        "test_case_comments.content": 2,
        "webhook_deliveries.event_payload": 2,
        "notification_logs.title": 3,
        "notification_logs.body": 2,
        f"redis:{LAST_RUN_KEY}": 1,
        f"redis:{LOCK_KEY}": 0,
        "users.*": 1,
    }


async def _age_stamps(db) -> None:
    """Set every ``updated_at`` of the touched tables to ``EARLIER``.

    SQLite's ``CURRENT_TIMESTAMP`` counts whole seconds, so a row written twice keeps its stamp unless
    the two writes fall in different seconds. From ``EARLIER``, a later write shows whenever it happens.
    """
    for name in TOUCHED:
        table = _t(name)
        if "updated_at" in table.c:
            await db.execute(update(table).values(updated_at=EARLIER))


async def _rows_written(db) -> int:
    """Rows this connection has inserted, updated or deleted so far (SQLite's own counter; an UPDATE that
    sets the value a row already holds counts too). ``maker`` has one connection (``StaticPool``)."""
    return (await db.execute(text("SELECT total_changes()"))).scalar_one()


async def test_a_rerun_reuses_the_pseudonym_and_changes_nothing(
    maker, revoke, retrain_redis
):
    async with maker() as db:
        await _seed(db)
        job_id = await _job(db)
        await db.commit()
        await erasure.run_postgres_phase(db, job_id=job_id, now=NOW)
        await _age_stamps(db)
        await db.commit()
        first = await _snapshot(db)
        written_before = await _rows_written(db)

        await erasure.run_postgres_phase(
            db, job_id=job_id, now=datetime(2027, 1, 1, tzinfo=timezone.utc)
        )
        await db.commit()
        written = await _rows_written(db) - written_before
        second = await _snapshot(db)

    assert second == first
    # No row was written at all: a rewrite to the value a row already holds would not show in a table
    # that has no ``updated_at`` (``project_insights``, ``report_share_links``).
    assert written == 0
    assert first[("users", SUBJECT)]["username"] == PSEUDONYM


async def test_the_pseudonym_skips_one_already_taken_by_someone_else(
    maker, revoke, retrain_redis
):
    async with maker() as db:
        await _seed(db)
        await db.execute(
            insert(_t("users")).values(
                id=uuid.uuid4(),
                username=PSEUDONYM,
                email="squatter@example.org",
                hashed_password="x",
                role="VIEWER",
            )
        )
        job_id = await _job(db)
        await db.commit()
        await erasure.run_postgres_phase(db, job_id=job_id, now=NOW)
        await db.commit()
        user = (
            await db.execute(select(_t("users")).where(_t("users").c.id == SUBJECT))
        ).one()
        comment = (
            await db.execute(
                select(_t("test_case_comments").c.content).where(
                    _t("test_case_comments").c.content.like("ping%")
                )
            )
        ).scalar_one()
    longer = "erased-" + SUBJECT.hex[:12]
    assert user.username == longer and user.email == f"{longer}@erased.invalid"
    assert comment == f"ping @{longer} please"


@pytest.mark.parametrize("kind", [None, KIND_EXPORT])
async def test_the_phase_needs_an_erasure_job(maker, revoke, kind):
    async with maker() as db:
        await _seed(db)
        job_id = uuid.uuid4() if kind is None else await _job(db, kind=kind)
        with pytest.raises(LookupError):
            await erasure.run_postgres_phase(db, job_id=job_id, now=NOW)
    revoke.assert_not_awaited()


# ── the row helpers ──────────────────────────────────────────────────────────


def _location(key: str):
    return next(location for location in INVENTORY if location.key == key)


def _person() -> erasure.Identity:
    return erasure.Identity(
        user_id=SUBJECT,
        username="alice",
        email="alice@example.org",
        full_name="Alice Smith",
    )


async def test_rewrite_rows_pages_through_every_match(maker, monkeypatch):
    monkeypatch.setattr(erasure, "REWRITE_BATCH_ROWS", 2)
    comments = _t("test_case_comments")
    async with maker() as db:
        for index in range(5):
            await db.execute(
                insert(comments).values(
                    content=f"#{index} @alice",
                    author_id=CAROL,
                    updated_at=EARLIER,
                )
            )
        await db.execute(
            insert(comments).values(
                content="@alice2 only", author_id=CAROL, updated_at=EARLIER
            )
        )
        changed = await erasure._rewrite_rows(
            db,
            _location("test_case_comments.content"),
            _person(),
            ("content",),
            lambda value: {
                "content": erasure.rewrite_mentions(
                    value["content"], username="alice", pseudonym=PSEUDONYM
                )
            },
            keep=("updated_at",),
        )
        rows = (
            await db.execute(
                select(comments.c.content, comments.c.updated_at).order_by(
                    comments.c.content
                )
            )
        ).all()
    assert changed == 5
    assert sorted(content for content, _ in rows) == sorted(
        [f"#{index} @{PSEUDONYM}" for index in range(5)] + ["@alice2 only"]
    )
    assert {stamp for _, stamp in rows} == {
        EARLIER
    }  # ``keep``: the onupdate stamp did not move


async def test_a_location_without_a_row_filter_is_refused(maker):
    unfiltered = _location("users.*")
    async with maker() as db:
        with pytest.raises(RuntimeError, match="no row filter"):
            await erasure._delete_location(
                db, dataclasses.replace(unfiltered, table="api_keys"), _person(), None
            )
        with pytest.raises(RuntimeError, match="no row filter"):
            await erasure._update_where(db, unfiltered, _person(), username="x")
        with pytest.raises(RuntimeError, match="no row filter"):
            await erasure._rewrite_rows(db, unfiltered, _person(), ("username",), dict)


async def test_an_audit_table_is_never_deleted_from(maker):
    audit = _t("access_audit_logs")
    async with maker() as db:
        await db.execute(
            insert(audit).values(id=uuid.uuid4(), action="x", target_user_id=SUBJECT)
        )
        location = dataclasses.replace(
            _location("api_keys.user_id"),
            key="access_audit_logs.target_user_id",
            table="access_audit_logs",
            column="target_user_id",
        )
        with pytest.raises(RuntimeError, match="audit table"):
            await erasure._delete_location(db, location, _person(), None)
        assert (await db.execute(select(audit.c.id))).first() is not None


# ── the retrain keys ─────────────────────────────────────────────────────────


async def test_retrain_keys_are_rewritten_on_the_old_username_only():
    last = {"triggered_by": "user:alice", "status": "ok", "finished_at": "2026-12-01"}
    other = json.dumps({"triggered_by": "user:alice2"})
    redis = FakeRedis({LAST_RUN_KEY: json.dumps(last), LOCK_KEY: other})
    counts = await erasure.rewrite_retrain_keys(
        old_username="alice", pseudonym=PSEUDONYM, redis=redis
    )
    assert counts == {f"redis:{LAST_RUN_KEY}": 1, f"redis:{LOCK_KEY}": 0}
    assert json.loads(redis.values[LAST_RUN_KEY]) == {
        **last,
        "triggered_by": f"user:{PSEUDONYM}",
    }
    assert redis.values[LOCK_KEY] == other
    assert redis.sets == [(LAST_RUN_KEY, {"xx": True, "keepttl": True})]


async def test_retrain_keys_tolerate_absent_odd_and_vanished_values():
    redis = FakeRedis({LAST_RUN_KEY: "[1, 2]"})
    assert await erasure.rewrite_retrain_keys(
        old_username="alice", pseudonym=PSEUDONYM, redis=redis
    ) == {
        f"redis:{LAST_RUN_KEY}": 0,
        f"redis:{LOCK_KEY}": 0,
    }
    # The key expired between GET and SET XX: nothing written, nothing counted.
    vanished = FakeRedis(
        {LOCK_KEY: json.dumps({"triggered_by": "user:alice"})}, set_result=None
    )
    assert await erasure.rewrite_retrain_keys(
        old_username="alice", pseudonym=PSEUDONYM, redis=vanished
    ) == {
        f"redis:{LAST_RUN_KEY}": 0,
        f"redis:{LOCK_KEY}": 0,
    }


async def test_a_redis_failure_is_not_fatal():
    assert (
        await erasure.rewrite_retrain_keys(
            old_username="alice", pseudonym=PSEUDONYM, redis=BrokenRedis()
        )
        == {}
    )


async def test_the_subject_record_reads_erased_for_the_projection(
    maker, revoke, retrain_redis
):
    async with maker() as db:
        await _seed(db)
        job_id = await _job(db)
        await db.commit()
        await erasure.run_postgres_phase(db, job_id=job_id, now=NOW)
        await db.commit()
        assert await erasure.erased_ids(db, [SUBJECT, LOOKALIKE, CAROL, None]) == {
            SUBJECT
        }
        subject = await db.get(User, SUBJECT)
        assert (
            erasure.erased_display(erased_at=subject.erased_at, name=subject.full_name)
            == ERASED_DISPLAY
        )
        job = await db.get(SubjectRightsJob, job_id)
    assert job.kind == KIND_ERASURE
