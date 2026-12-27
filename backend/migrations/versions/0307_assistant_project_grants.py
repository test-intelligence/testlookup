"""Bind assistant consent to one user, verified link, client and project.

Revision ID: 0307
Revises: 0306
"""

from alembic import op

revision = "0307"
down_revision = "0306"
branch_labels = None
depends_on = None

_BINDING = """
    link_id uuid NOT NULL,
    user_id uuid NOT NULL,
    FOREIGN KEY (link_id,user_id) REFERENCES assistant_identity_link(id,user_id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    client_id varchar(512) NOT NULL CHECK (btrim(client_id) <> ''),
    resource varchar(512) NOT NULL CHECK (resource LIKE 'https://_%'),
    scope text NOT NULL CHECK (scope = 'testlookup.project.read'),
    policy_version integer NOT NULL CHECK (policy_version > 0),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at)
"""


def upgrade() -> None:
    op.execute("""CREATE TABLE assistant_identity_link (
        id uuid PRIMARY KEY,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        issuer varchar(512) NOT NULL CHECK (issuer LIKE 'https://_%'),
        subject varchar(255) NOT NULL CHECK (btrim(subject) <> ''),
        evidence_id uuid NOT NULL UNIQUE,
        sso_config_id uuid,
        federated_id uuid,
        login_client varchar(255),
        CHECK ((sso_config_id IS NULL AND federated_id IS NULL AND login_client IS NULL)
        OR (sso_config_id IS NOT NULL AND federated_id IS NOT NULL AND login_client IS NOT NULL AND length(login_client)>0)),
        linked_at timestamptz NOT NULL DEFAULT statement_timestamp(),
        revoked_at timestamptz,
        UNIQUE(id,user_id)
    )""")
    op.execute("""CREATE UNIQUE INDEX uq_assistant_live_subject ON assistant_identity_link(issuer,subject)
                  WHERE revoked_at IS NULL""")
    op.execute("CREATE INDEX ix_assistant_link_user ON assistant_identity_link(user_id)")
    # One allocation per AS transaction, including declined and abandoned
    # prompts. Keep only a digest after the pending row disappears.
    op.execute("""CREATE TABLE assistant_consent_replay (
        transaction_digest bytea PRIMARY KEY CHECK (octet_length(transaction_digest)=32)
    )""")
    op.execute(f"""CREATE TABLE assistant_consent (
        handle_digest bytea PRIMARY KEY CHECK (octet_length(handle_digest)=32),
        session_digest bytea NOT NULL CHECK (octet_length(session_digest)=32),
        transaction_digest bytea NOT NULL UNIQUE REFERENCES assistant_consent_replay(transaction_digest) CHECK (octet_length(transaction_digest)=32),
        {_BINDING},
        CHECK (expires_at <= created_at + interval '5 minutes')
    )""")
    op.execute(f"""CREATE TABLE assistant_oauth_grant (
        id uuid PRIMARY KEY,
        {_BINDING},
        version integer NOT NULL CHECK (version=1),
        provider_binding uuid NOT NULL UNIQUE,
        assurance_id uuid NOT NULL,
        revoked_at timestamptz,
        revoke_reason text CHECK (revoke_reason IN ('withdrawn','replaced','authority','restore','audit_fault','replay','consumer')),
        CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
        CHECK (expires_at <= created_at + interval '720 hours')
    )""")
    op.execute("""CREATE UNIQUE INDEX uq_assistant_grant_active ON assistant_oauth_grant(user_id,client_id,resource)
                  WHERE revoked_at IS NULL""")
    # These indexes belong to the new tables created above; keep targets explicit.
    op.execute(
        "CREATE INDEX ix_assistant_consent_project_id ON assistant_consent(project_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_consent_user_id ON assistant_consent(user_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_consent_link_id ON assistant_consent(link_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_consent_expires_at ON assistant_consent(expires_at)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_oauth_grant_project_id ON assistant_oauth_grant(project_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_oauth_grant_user_id ON assistant_oauth_grant(user_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_oauth_grant_link_id ON assistant_oauth_grant(link_id)"
    )
    op.execute(
        "CREATE INDEX ix_assistant_oauth_grant_expires_at ON assistant_oauth_grant(expires_at)"
    )
    op.execute("""CREATE FUNCTION assistant_claim_transaction() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            RAISE EXCEPTION 'immutable transaction record' USING ERRCODE='23514';
        END IF;
        INSERT INTO assistant_consent_replay(transaction_digest) VALUES (NEW.transaction_digest);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'missing transaction receipt' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$""")
    op.execute("""DO $$ BEGIN
        EXECUTE format('ALTER FUNCTION %I.assistant_claim_transaction() SET search_path TO pg_catalog, %I, pg_temp',
                       current_schema(),current_schema());
    END $$""")
    op.execute("""CREATE TRIGGER claim_assistant_transaction BEFORE INSERT ON assistant_consent
                   FOR EACH ROW EXECUTE FUNCTION assistant_claim_transaction()""")
    op.execute("""CREATE TRIGGER preserve_assistant_transactions BEFORE UPDATE OR DELETE OR TRUNCATE
                   ON assistant_consent_replay FOR EACH STATEMENT EXECUTE FUNCTION assistant_claim_transaction()""")
    # Disposable static-client adapter. Never persist a provider credential or raw handle.
    op.execute("""CREATE TABLE assistant_protocol_receipt (
        digest bytea PRIMARY KEY CHECK (octet_length(digest)=32),
        context_digest bytea NOT NULL CHECK (octet_length(context_digest)=32),
        kind text NOT NULL CHECK (kind IN ('pending','code','access','refresh')),
        grant_id uuid REFERENCES assistant_oauth_grant(id) ON DELETE CASCADE,
        created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
        expires_at timestamptz NOT NULL,
        spent_at timestamptz,
        CHECK ((kind='pending')=(grant_id IS NULL)),
        CHECK (spent_at IS NULL OR spent_at>=created_at),
        CHECK (expires_at>created_at AND expires_at<=created_at + CASE kind
            WHEN 'code' THEN interval '90 seconds' WHEN 'refresh' THEN interval '24 hours'
            ELSE interval '5 minutes' END)
    )""")
    op.execute("CREATE INDEX ix_assistant_receipt_expiry ON assistant_protocol_receipt(expires_at)")
    op.execute("""CREATE UNIQUE INDEX uq_assistant_live_receipt ON assistant_protocol_receipt(grant_id,kind)
        WHERE spent_at IS NULL AND grant_id IS NOT NULL""")
    op.execute("CREATE INDEX ix_assistant_receipt_grant ON assistant_protocol_receipt(grant_id)")
    op.execute("""CREATE FUNCTION assistant_spend_once() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.spent_at IS NOT NULL OR NEW.spent_at IS NULL
            OR (to_jsonb(OLD)-'spent_at') IS DISTINCT FROM (to_jsonb(NEW)-'spent_at') THEN
            RAISE EXCEPTION 'immutable protocol receipt' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER assistant_protocol_once BEFORE UPDATE ON assistant_protocol_receipt
        FOR EACH ROW EXECUTE FUNCTION assistant_spend_once()""")
    # No grant FK. Deleting an account must not lose the disconnect request.
    op.execute("""CREATE TABLE assistant_disconnect (
        provider_binding uuid PRIMARY KEY,
        queued_at timestamptz,
        lease_id uuid,
        lease_until timestamptz,
        confirmed_at timestamptz,
        CHECK ((lease_id IS NULL)=(lease_until IS NULL)),
        CHECK (lease_until IS NULL OR (queued_at IS NOT NULL AND lease_until>queued_at)),
        CHECK (confirmed_at IS NULL OR (queued_at IS NOT NULL AND confirmed_at>=queued_at AND lease_id IS NULL))
    )""")
    op.execute("""CREATE INDEX ix_assistant_disconnect_due ON assistant_disconnect(queued_at,provider_binding)
        WHERE queued_at IS NOT NULL AND confirmed_at IS NULL""")
    op.execute("""CREATE FUNCTION assistant_disconnect_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP='INSERT' THEN
            INSERT INTO assistant_disconnect(provider_binding,queued_at)
            VALUES(NEW.provider_binding,NEW.revoked_at);
          ELSIF OLD.revoked_at IS NULL THEN
            UPDATE assistant_disconnect SET queued_at=clock_timestamp()
              WHERE provider_binding=OLD.provider_binding AND queued_at IS NULL;
          ELSE
            RETURN NULL;
          END IF;
          IF NOT FOUND THEN RAISE EXCEPTION 'disconnect reservation missing'; END IF;
          RETURN NULL;
        END $$""")
    op.execute("""DO $$ BEGIN
        EXECUTE format('ALTER FUNCTION %I.assistant_disconnect_event() SET search_path TO pg_catalog, %I, pg_temp',
                       current_schema(),current_schema());
    END $$""")
    op.execute("""CREATE TRIGGER enqueue_assistant_disconnect AFTER INSERT OR UPDATE OF revoked_at OR DELETE
        ON assistant_oauth_grant FOR EACH ROW EXECUTE FUNCTION assistant_disconnect_event()""")
    op.execute("""CREATE TRIGGER preserve_assistant_disconnect BEFORE DELETE OR TRUNCATE
        ON assistant_disconnect FOR EACH STATEMENT EXECUTE FUNCTION assistant_claim_transaction()""")
    op.execute("""CREATE FUNCTION assistant_disconnect_transition() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.provider_binding=OLD.provider_binding AND OLD.confirmed_at IS NULL THEN
            IF OLD.queued_at IS NULL AND NEW.queued_at IS NOT NULL AND NEW.lease_id IS NULL
              AND NEW.confirmed_at IS NULL THEN RETURN NEW; END IF;
            IF OLD.queued_at=NEW.queued_at THEN
              IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id
                AND (OLD.lease_until IS NULL OR OLD.lease_until<=clock_timestamp())
                AND NEW.lease_until>clock_timestamp() AND NEW.lease_until<=clock_timestamp()+interval '1 minute'
                THEN RETURN NEW; END IF;
              IF OLD.lease_until>clock_timestamp() AND NEW.confirmed_at IS NOT NULL
                AND NEW.lease_id IS NULL THEN RETURN NEW; END IF;
            END IF;
          END IF;
          RAISE EXCEPTION 'invalid disconnect transition' USING ERRCODE='23514';
        END $$""")
    op.execute("""CREATE TRIGGER protect_assistant_disconnect BEFORE UPDATE ON assistant_disconnect
        FOR EACH ROW EXECUTE FUNCTION assistant_disconnect_transition()""")
    # Only terminal revocation can alter bindings. The consent record is delete-on-consumption.
    op.execute("""CREATE FUNCTION assistant_binding_guard() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME='assistant_consent' THEN
        RAISE EXCEPTION 'immutable consent' USING ERRCODE='23514';
      END IF;
      IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
         OR (to_jsonb(OLD) - 'revoked_at' - 'revoke_reason') IS DISTINCT FROM
            (to_jsonb(NEW) - 'revoked_at' - 'revoke_reason') THEN
        RAISE EXCEPTION 'immutable assistant binding' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$""")
    for table in ("assistant_identity_link", "assistant_consent", "assistant_oauth_grant"):
        op.execute(f"""CREATE TRIGGER protect_assistant_binding BEFORE UPDATE ON {table}
                       FOR EACH ROW EXECUTE FUNCTION assistant_binding_guard()""")
    # Lifecycle writes share the caller's transaction, including grant retirement
    # by triggers, project reset, logout and restore. No raw provider identifiers.
    # nextval survives transaction abort, so a failed retirement cannot silently
    # reactivate a grant when audit writes start succeeding again. No IDs here.
    op.execute("CREATE SEQUENCE assistant_audit_fault AS bigint CACHE 1 NO CYCLE")
    op.execute("""CREATE FUNCTION assistant_record_change() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE client text; policy integer; event text; target_id uuid; actor uuid; project uuid; grant_ref uuid; kind text; details jsonb;
    BEGIN
        IF TG_TABLE_NAME='assistant_protocol_receipt' THEN
            SELECT user_id,project_id,id,client_id,policy_version INTO STRICT target_id,project,grant_ref,client,policy
              FROM assistant_oauth_grant WHERE id=NEW.grant_id;
            event:='issued';
            kind:='oauth_grant';
            details:=jsonb_build_object('outcome','recorded','credential_kind',kind,'grant_id',grant_ref,
                'policy_version',policy,'client_digest',encode(sha256(convert_to(client,'UTF8')),'hex'));
        ELSIF TG_TABLE_NAME='assistant_identity_link' THEN
            target_id:=NEW.user_id;
            event:=CASE WHEN TG_OP='INSERT' THEN 'linked' ELSE 'unlinked' END;
            details:=jsonb_build_object('outcome','recorded');
        ELSE
            target_id:=NEW.user_id;
            project:=NEW.project_id;
            grant_ref:=NEW.id;
            kind:='oauth_grant';
            event:=CASE WHEN TG_OP='INSERT' THEN 'granted' ELSE 'revoked' END;
            IF TG_OP='INSERT' OR NEW.revoke_reason IN ('withdrawn','replaced') THEN
                actor:=NEW.user_id;
            END IF;
            details:=jsonb_build_object('outcome','recorded','reason',NEW.revoke_reason,
                'credential_kind',kind,'grant_id',grant_ref,'policy_version',NEW.policy_version,
                'client_digest',encode(sha256(convert_to(NEW.client_id,'UTF8')),'hex'));
        END IF;
        BEGIN
        INSERT INTO access_audit_logs
          (id,actor_user_id,target_user_id,project_id,action,actor_credential_kind,
           actor_credential_id,after_value,created_at)
        VALUES (gen_random_uuid(),actor,target_id,project,'assistant.'||event,kind,
          grant_ref,details || jsonb_build_object('binding_digest',encode(sha256(convert_to(
            target_id::text || '/' || coalesce(project::text,''),'UTF8')),'hex')),clock_timestamp());
        IF NOT FOUND THEN RAISE EXCEPTION 'missing assistant audit receipt'; END IF;
        EXCEPTION WHEN query_canceled OR OTHERS THEN
            PERFORM nextval('assistant_audit_fault');
            RAISE;
        END;
        RETURN NULL;
    END $$""")
    op.execute("""DO $$ BEGIN
        EXECUTE format('ALTER FUNCTION %I.assistant_record_change() SET search_path TO pg_catalog, %I, pg_temp',
                       current_schema(),current_schema());
    END $$""")
    op.execute("""CREATE TRIGGER audit_assistant_issue AFTER INSERT ON assistant_protocol_receipt
        FOR EACH ROW WHEN (NEW.kind='access') EXECUTE FUNCTION assistant_record_change()""")
    op.execute("""CREATE TRIGGER audit_assistant_link AFTER INSERT OR UPDATE OF revoked_at
                  ON assistant_identity_link FOR EACH ROW EXECUTE FUNCTION assistant_record_change()""")
    op.execute("""CREATE TRIGGER audit_assistant_grant AFTER INSERT OR UPDATE OF revoked_at
                  ON assistant_oauth_grant FOR EACH ROW EXECUTE FUNCTION assistant_record_change()""")
    # A re-created identity or a reactivated configuration cannot revive an old link.
    # Preserve the binding record for audit, even on parent deletion.
    op.execute("""CREATE FUNCTION assistant_retire_federation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_TABLE_NAME='federated_identities' THEN
            UPDATE assistant_identity_link SET revoked_at=clock_timestamp()
            WHERE federated_id=OLD.id AND revoked_at IS NULL;
        ELSE
            UPDATE assistant_identity_link SET revoked_at=clock_timestamp()
            WHERE sso_config_id=OLD.id AND revoked_at IS NULL;
        END IF;
        RETURN NULL;
    END $$""")
    op.execute("""DO $$ BEGIN
        EXECUTE format('ALTER FUNCTION %I.assistant_retire_federation() SET search_path TO pg_catalog, %I, pg_temp',
                       current_schema(),current_schema());
    END $$""")
    for table, fields, ref in (
        (
            "sso_configurations",
            (
                "id",
                "provider_type",
                "is_active",
                "oidc_issuer",
                "oidc_client_id",
                "enforcement_mode",
                "role_mapping",
                "default_role",
                "oidc_groups_claim",
                "oidc_scopes",
                "link_existing_accounts_by_email",
            ),
            "sso_config_id",
        ),
        ("federated_identities", ("id", "user_id", "sso_config_id", "external_id"), "federated_id"),
    ):
        op.execute(f"""CREATE INDEX ix_assistant_live_{ref} ON assistant_identity_link({ref})
            WHERE revoked_at IS NULL AND {ref} IS NOT NULL""")
        changes = " OR ".join(f"to_jsonb(OLD.{k}) IS DISTINCT FROM to_jsonb(NEW.{k})" for k in fields)
        op.execute(f"""CREATE TRIGGER assistant_federation_change AFTER UPDATE ON {table}
            FOR EACH ROW WHEN ({changes}) EXECUTE FUNCTION assistant_retire_federation()""")
        op.execute(f"""CREATE TRIGGER assistant_federation_delete AFTER DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION assistant_retire_federation()""")
    # Make loss of authority permanent even when an account or membership is later restored.
    op.execute("""CREATE FUNCTION assistant_retire_authority() RETURNS trigger
    LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    DECLARE uid uuid; pid uuid; lid uuid;
    BEGIN
        IF TG_TABLE_NAME='users' THEN
            uid:=OLD.id;
            IF NEW.erased_at IS NOT NULL THEN
                DELETE FROM assistant_identity_link WHERE user_id=uid;
                RETURN NULL;
            END IF;
        ELSIF TG_TABLE_NAME='projects' THEN pid:=OLD.id;
        ELSIF TG_TABLE_NAME='project_members' THEN uid:=OLD.user_id; pid:=OLD.project_id;
        ELSIF TG_TABLE_NAME='settings_audit_log' THEN
            pid:=(NEW.changed_fields->>'project_id')::uuid;
            IF pid IS NULL THEN RAISE EXCEPTION 'missing reset project'; END IF;
        ELSIF TG_TABLE_NAME='auth_token_revocations' THEN
            uid:=NEW.user_id;
            -- Serialize logout everywhere with consent approval and issuance.
            PERFORM id FROM users WHERE id=uid FOR UPDATE;
        ELSE lid:=OLD.id;
        END IF;
        -- A parent deletion already cascades through link/project. An
        -- intermediate update here can observe the link after its deletion.
        IF TG_TABLE_NAME='project_members' AND TG_OP='DELETE' THEN
            IF NOT EXISTS(SELECT FROM users WHERE id=uid)
               OR NOT EXISTS(SELECT FROM projects WHERE id=pid) THEN
                RETURN NULL;
            END IF;
        END IF;
        DELETE FROM assistant_consent WHERE (uid IS NULL OR user_id=uid)
          AND (pid IS NULL OR project_id=pid) AND (lid IS NULL OR link_id=lid);
        UPDATE assistant_oauth_grant SET revoked_at=clock_timestamp(),revoke_reason='authority'
          WHERE revoked_at IS NULL AND (uid IS NULL OR user_id=uid)
          AND (pid IS NULL OR project_id=pid) AND (lid IS NULL OR link_id=lid);
        RETURN NULL;
    END $$""")
    # Pin references to the schema where Alembic installed the tables.
    op.execute("""DO $$ BEGIN
        EXECUTE format('ALTER FUNCTION %I.assistant_retire_authority() SET search_path TO pg_catalog, %I, pg_temp',
                       current_schema(),current_schema());
    END $$""")
    # Both reset modes lock the project and append a settings audit row in
    # the reset transaction. Cover older writers during a rolling upgrade too.
    op.execute("""CREATE TRIGGER retire_assistant_reset AFTER INSERT ON settings_audit_log
        FOR EACH ROW WHEN (NEW.action='reset' AND NEW.setting_key IN ('project_reset.runs','project_reset.full'))
        EXECUTE FUNCTION assistant_retire_authority()""")
    op.execute("""CREATE TRIGGER retire_assistant_cutoff AFTER INSERT OR UPDATE OF valid_from ON auth_token_revocations
        FOR EACH ROW WHEN (NEW.valid_from IS NOT NULL AND NEW.user_id IS NOT NULL)
        EXECUTE FUNCTION assistant_retire_authority()""")
    for table, event in _events():
        # Do not retire grants on no-op writes from a reconciler.
        if "DELETE OR" in event:
            op.execute(f"""CREATE TRIGGER retire_assistant_delete AFTER DELETE ON {table}
                           FOR EACH ROW EXECUTE FUNCTION assistant_retire_authority()""")
            event = event.removeprefix("DELETE OR ")
        fields = event.removeprefix("UPDATE OF ").split(", ")
        changes = " OR ".join(f"OLD.{k} IS DISTINCT FROM NEW.{k}" for k in fields)
        op.execute(f"""CREATE TRIGGER retire_assistant_authority AFTER {event} ON {table}
                       FOR EACH ROW WHEN ({changes}) EXECUTE FUNCTION assistant_retire_authority()""")


def _events():
    return (
        (
            "users",
            "UPDATE OF is_active, principal_type, is_service_account, is_synthetic, must_change_password, erased_at, role, additional_roles, hashed_password, has_local_password, mfa_enabled, mfa_enrolled_at",
        ),
        ("projects", "UPDATE OF is_active, archived_at"),
        ("project_members", "DELETE OR UPDATE OF user_id, project_id, role, additional_roles"),
        ("assistant_identity_link", "UPDATE OF revoked_at"),
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM assistant_identity_link) THEN
         RAISE EXCEPTION 'preserve link and revocation history, disable the feature instead';
      END IF;
    END $$""")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM assistant_consent_replay) THEN
          RAISE EXCEPTION 'preserve consent replay history';
      END IF;
    END $$""")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM assistant_protocol_receipt) THEN
         RAISE EXCEPTION 'preserve protocol history';
      END IF;
    END $$""")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM assistant_disconnect) THEN RAISE EXCEPTION 'preserve disconnect history'; END IF;
    END $$""")
    op.execute("DROP TRIGGER enqueue_assistant_disconnect ON assistant_oauth_grant")
    op.execute("DROP FUNCTION assistant_disconnect_event()")
    op.execute("DROP TABLE assistant_disconnect")
    op.execute("DROP FUNCTION assistant_disconnect_transition()")
    op.execute("DROP TABLE assistant_protocol_receipt")
    op.execute("DROP FUNCTION assistant_spend_once()")
    op.execute("DROP TRIGGER claim_assistant_transaction ON assistant_consent")
    op.execute("DROP TRIGGER preserve_assistant_transactions ON assistant_consent_replay")
    op.execute("DROP FUNCTION assistant_claim_transaction()")
    op.execute("DROP TRIGGER audit_assistant_grant ON assistant_oauth_grant")
    op.execute("DROP TRIGGER audit_assistant_link ON assistant_identity_link")
    op.execute("DROP FUNCTION assistant_record_change()")
    op.execute("DROP SEQUENCE assistant_audit_fault")
    op.execute("DROP TRIGGER retire_assistant_reset ON settings_audit_log")
    op.execute("DROP TRIGGER retire_assistant_cutoff ON auth_token_revocations")
    op.execute("DROP TRIGGER retire_assistant_delete ON project_members")
    for table, _ in _events():
        op.execute(f"DROP TRIGGER retire_assistant_authority ON {table}")
    op.execute("DROP FUNCTION assistant_retire_authority()")
    for table in ("sso_configurations", "federated_identities"):
        op.execute(f"DROP TRIGGER assistant_federation_change ON {table}")
        op.execute(f"DROP TRIGGER assistant_federation_delete ON {table}")
    op.execute("DROP FUNCTION assistant_retire_federation()")
    for table in ("assistant_oauth_grant", "assistant_consent", "assistant_identity_link"):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP TABLE assistant_consent_replay")
    op.execute("DROP FUNCTION assistant_binding_guard()")
