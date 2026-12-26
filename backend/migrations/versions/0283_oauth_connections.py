"""OAuth sign-in for assistants that connect to the MCP server.

Four tables: the clients that may ask a person to sign in, the connections
people approved, the one-use codes that start one, and the tokens of each
connection (hashes only). Nothing is written to them unless
``MCP_OAUTH_ENABLED`` is on.

Revision ID: 0283
Revises: 0282
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0283"
down_revision = "0282"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _when(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _owned_by(name: str, target: str, *, ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "oauth_clients",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("client_id", sa.String(500), nullable=False, unique=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("redirect_uris", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _when("document_expires_at", nullable=True),
        _owned_by("created_by_id", "users.id", ondelete="SET NULL", nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('metadata_document', 'registered')", name="ck_oauth_client_kind"),
    )
    op.create_table(
        "oauth_grants",
        sa.Column("id", _UUID, primary_key=True),
        _owned_by("user_id", "users.id"),
        _owned_by("project_id", "projects.id"),
        _owned_by("client_pk", "oauth_clients.id"),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("resource", sa.String(500), nullable=False),
        _when("approved_at"),
        _when("expires_at"),
        _when("last_used_at", nullable=True),
        sa.Column("client_address", sa.String(45), nullable=True),
        sa.Column("client_agent", sa.String(300), nullable=True),
        _when("revoked_at", nullable=True),
        sa.Column("revoked_reason", sa.String(40), nullable=True),
        _owned_by("revoked_by_id", "users.id", ondelete="SET NULL", nullable=True),
    )
    op.create_index("ix_oauth_grant_user", "oauth_grants", ["user_id"])
    op.create_index("ix_oauth_grant_project", "oauth_grants", ["project_id"])
    op.create_index("ix_oauth_grant_client", "oauth_grants", ["client_pk"])
    op.create_index("ix_oauth_grant_expires", "oauth_grants", ["expires_at"])
    op.create_table(
        "oauth_authorization_codes",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        _owned_by("client_pk", "oauth_clients.id"),
        _owned_by("user_id", "users.id"),
        _owned_by("project_id", "projects.id"),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("resource", sa.String(500), nullable=False),
        sa.Column("redirect_uri", sa.String(1000), nullable=False),
        sa.Column("code_challenge", sa.String(128), nullable=False),
        _when("created_at"),
        _when("expires_at"),
        _when("used_at", nullable=True),
        _owned_by("grant_id", "oauth_grants.id", ondelete="SET NULL", nullable=True),
        sa.Column("client_address", sa.String(45), nullable=True),
        sa.Column("client_agent", sa.String(300), nullable=True),
    )
    op.create_index("ix_oauth_code_user", "oauth_authorization_codes", ["user_id"])
    op.create_index("ix_oauth_code_expires", "oauth_authorization_codes", ["expires_at"])
    op.create_table(
        "oauth_tokens",
        sa.Column("id", _UUID, primary_key=True),
        _owned_by("grant_id", "oauth_grants.id"),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scopes", sa.JSON(), nullable=False),
        _when("issued_at"),
        _when("expires_at"),
        _when("replaced_at", nullable=True),
        sa.CheckConstraint("kind IN ('access', 'refresh')", name="ck_oauth_token_kind"),
    )
    op.create_index("ix_oauth_token_grant", "oauth_tokens", ["grant_id"])
    op.create_index("ix_oauth_token_expires", "oauth_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_table("oauth_tokens")
    op.drop_table("oauth_authorization_codes")
    op.drop_table("oauth_grants")
    op.drop_table("oauth_clients")
