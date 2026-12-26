"""Core table metadata. Only migration 0288 installs the required PostgreSQL guards."""

import sqlalchemy as sa
from app.db.postgres import Base

metadata = Base.metadata
instant = sa.DateTime(timezone=True)


def uid(key, *args, **kwargs):
    return sa.Column(key, sa.Uuid, *args, nullable=False, **kwargs)


def created(key):
    return sa.Column(key, instant, nullable=False, server_default=sa.text("statement_timestamp()"))


def binding(name):
    return (
        uid("link_id"),
        uid("user_id"),
        sa.ForeignKeyConstraint(
            ["link_id", "user_id"],
            ["assistant_identity_link.id", "assistant_identity_link.user_id"],
            ondelete="CASCADE",
        ),
        uid("project_id", sa.ForeignKey("projects.id", ondelete="CASCADE")),
        sa.Column("client_id", sa.String(512), nullable=False),
        sa.Column("resource", sa.String(512), nullable=False),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("policy_version", sa.Integer, nullable=False),
        created("created_at"),
        sa.Column("expires_at", instant, nullable=False),
        sa.CheckConstraint("btrim(client_id) <> ''").ddl_if(dialect="postgresql"),
        sa.CheckConstraint("resource LIKE 'https://_%'"),
        sa.CheckConstraint("scope = 'testlookup.project.read'"),
        sa.CheckConstraint("policy_version > 0"),
        sa.CheckConstraint("expires_at > created_at"),
        *(sa.Index(f"ix_{name}_{key}", key) for key in ("project_id", "user_id", "link_id", "expires_at")),
    )


link = sa.Table(
    "assistant_identity_link",
    metadata,
    uid("id", primary_key=True),
    uid("user_id", sa.ForeignKey("users.id", ondelete="CASCADE")),
    sa.Column("issuer", sa.String(512), nullable=False),
    sa.Column("subject", sa.String(255), nullable=False),
    uid("evidence_id", unique=True),
    sa.Column("sso_config_id", sa.Uuid),
    sa.Column("federated_id", sa.Uuid),
    sa.Column("login_client", sa.String(255)),
    sa.CheckConstraint("""(sso_config_id IS NULL AND federated_id IS NULL AND login_client IS NULL)
        OR (sso_config_id IS NOT NULL AND federated_id IS NOT NULL AND login_client IS NOT NULL AND length(login_client)>0)"""),
    created("linked_at"),
    sa.Column("revoked_at", instant),
    sa.CheckConstraint("issuer LIKE 'https://_%'"),
    sa.CheckConstraint("btrim(subject) <> ''").ddl_if(dialect="postgresql"),
    sa.UniqueConstraint("id", "user_id"),
    sa.Index(
        "uq_assistant_live_subject",
        "issuer",
        "subject",
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL"),
    ),
    sa.Index("ix_assistant_link_user", "user_id"),
    *(
        sa.Index(
            f"ix_assistant_live_{ref}",
            ref,
            postgresql_where=sa.text(f"revoked_at IS NULL AND {ref} IS NOT NULL"),
        )
        for ref in ("sso_config_id", "federated_id")
    ),
)

replay = sa.Table(
    "assistant_consent_replay",
    metadata,
    sa.Column("transaction_digest", sa.LargeBinary, primary_key=True),
    sa.CheckConstraint("octet_length(transaction_digest)=32").ddl_if(dialect="postgresql"),
)

consent = sa.Table(
    "assistant_consent",
    metadata,
    sa.Column("handle_digest", sa.LargeBinary, primary_key=True),
    sa.Column("session_digest", sa.LargeBinary, nullable=False),
    sa.Column(
        "transaction_digest",
        sa.LargeBinary,
        sa.ForeignKey("assistant_consent_replay.transaction_digest"),
        nullable=False,
        unique=True,
    ),
    *binding("assistant_consent"),
    *(
        sa.CheckConstraint(f"octet_length({k}_digest)=32").ddl_if(dialect="postgresql")
        for k in ("handle", "session", "transaction")
    ),
    sa.CheckConstraint("expires_at <= created_at + interval '5 minutes'").ddl_if(dialect="postgresql"),
)

grant = sa.Table(
    "assistant_oauth_grant",
    metadata,
    uid("id", primary_key=True),
    *binding("assistant_oauth_grant"),
    sa.Column("version", sa.Integer, nullable=False),
    uid("provider_binding", unique=True),
    uid("assurance_id"),
    sa.Column("revoked_at", instant),
    sa.Column("revoke_reason", sa.Text),
    sa.CheckConstraint("version=1"),
    sa.CheckConstraint(
        "revoke_reason IN ('withdrawn','replaced','authority','restore','audit_fault','replay','consumer')"
    ),
    sa.CheckConstraint("(revoked_at IS NULL) = (revoke_reason IS NULL)"),
    sa.CheckConstraint("expires_at <= created_at + interval '720 hours'").ddl_if(dialect="postgresql"),
    sa.Index(
        "uq_assistant_grant_active",
        "user_id",
        "client_id",
        "resource",
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL"),
    ),
)

receipt = sa.Table(
    "assistant_protocol_receipt",
    metadata,
    sa.Column("digest", sa.LargeBinary, primary_key=True),
    sa.Column("context_digest", sa.LargeBinary, nullable=False),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("grant_id", sa.Uuid, sa.ForeignKey("assistant_oauth_grant.id", ondelete="CASCADE")),
    created("created_at"),
    sa.Column("expires_at", instant, nullable=False),
    sa.Column("spent_at", instant),
    sa.CheckConstraint("octet_length(digest)=32").ddl_if(dialect="postgresql"),
    sa.CheckConstraint("octet_length(context_digest)=32").ddl_if(dialect="postgresql"),
    sa.CheckConstraint("kind IN ('pending','code','access','refresh')"),
    sa.CheckConstraint("(kind='pending')=(grant_id IS NULL)"),
    sa.CheckConstraint("spent_at IS NULL OR spent_at>=created_at"),
    sa.CheckConstraint("""expires_at>created_at AND expires_at<=created_at + CASE kind
        WHEN 'code' THEN interval '90 seconds' WHEN 'refresh' THEN interval '24 hours'
        ELSE interval '5 minutes' END""").ddl_if(dialect="postgresql"),
    sa.Index("ix_assistant_receipt_expiry", "expires_at"),
    sa.Index("ix_assistant_receipt_grant", "grant_id"),
    sa.Index(
        "uq_assistant_live_receipt",
        "grant_id",
        "kind",
        unique=True,
        postgresql_where=sa.text("spent_at IS NULL AND grant_id IS NOT NULL"),
        sqlite_where=sa.text("spent_at IS NULL AND grant_id IS NOT NULL"),
    ),
)

disconnect = sa.Table(
    "assistant_disconnect",
    metadata,
    uid("provider_binding", primary_key=True),
    sa.Column("queued_at", instant),
    sa.Column("lease_id", sa.Uuid),
    sa.Column("lease_until", instant),
    sa.Column("confirmed_at", instant),
    sa.CheckConstraint("(lease_id IS NULL)=(lease_until IS NULL)"),
    sa.CheckConstraint("lease_until IS NULL OR (queued_at IS NOT NULL AND lease_until>queued_at)"),
    sa.CheckConstraint(
        "confirmed_at IS NULL OR (queued_at IS NOT NULL AND confirmed_at>=queued_at AND lease_id IS NULL)"
    ),
    sa.Index(
        "ix_assistant_disconnect_due",
        "queued_at",
        "provider_binding",
        postgresql_where=sa.text("queued_at IS NOT NULL AND confirmed_at IS NULL"),
        sqlite_where=sa.text("queued_at IS NOT NULL AND confirmed_at IS NULL"),
    ),
)
