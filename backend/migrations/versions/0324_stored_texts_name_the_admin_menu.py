"""Three texts that older migrations stored name the pages as the screen does now.

The sidebar item is Admin, with groups under it, and the pages were renamed.
Three texts written by migrations still sent the reader to "Settings > ...":

* the description of the feature flag ``suite_membership_legacy_writes`` (0251),
  shown on the Feature flags page: "Settings > Storage";
* the description of the feature flag ``agent_principals`` (0267): "Settings > AI agents";
* the hint of the refusal that the audit protection raises (0314), inside the
  function ``audit_protection_check``: "Settings > Audit".

Each is rewritten only while it is still the text the old migration wrote: a
description that an administrator changed is left alone, and so is a function
whose source no longer holds the old hint. The two descriptions are shown in the
web app and use its arrow; the hint is read in a database client or a log, so it
is written with ``>``, as the command line writes the same path.

Two rows of ``feature_flags`` at most are written (by key), and one function is
replaced with the same source but for the one sentence; its triggers stay as
they are, switched on or off. ``updated_at`` is not touched, so 0251 and 0267
still know their untouched rows.

Downgrade puts the old text back under the same condition: only where the new
text is still there.

Revision ID: 0324
Revises: 0322
"""
import sqlalchemy as sa
from alembic import op

revision = "0324"
down_revision = "0322"
branch_labels = None
depends_on = None

#: (flag key, the description the old migration wrote, the description now). Not named ``_FLAGS``:
#: this migration seeds no flag.
DESCRIPTIONS = (
    (
        "suite_membership_legacy_writes",
        "ON: the legacy suite-membership tables are still written and read (before the HYG-04 "
        "cutover). Turn OFF only from Settings > Storage when the cutover card says it is ready.",
        "ON: the legacy suite-membership tables are still written and read (before the HYG-04 "
        "cutover). Turn OFF only from Admin → System → Data & storage when the cutover card says it is ready.",
    ),
    (
        "agent_principals",
        "ON: AI agents can be registered for a sponsor (Settings > AI agents) and act with their scoped keys. "
        "OFF is the kill switch: every agent key is refused and the agent routes are hidden.",
        "ON: AI agents can be registered for a sponsor (Admin → AI → AI agents) and act with their scoped keys. "
        "OFF is the kill switch: every agent key is refused and the agent routes are hidden.",
    ),
)

UPDATE_SQL = "UPDATE feature_flags SET description = :becomes WHERE key = :key AND description = :was"

FUNCTION = "audit_protection_check"
OLD_HINT = "An administrator can turn the protection off under Settings > Audit. The change is recorded."
NEW_HINT = (
    "An administrator can turn the protection off under Admin > Security & access > Audit dashboard. "
    "The change is recorded."
)

#: Replaces ``{was}`` by ``{becomes}`` in the function's source, when the source holds it. The header is
#: the one 0314 wrote (``RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp``).
REWRITE_SQL = """
DO $rewrite$
DECLARE
    fn regprocedure := to_regprocedure('{function}()');
    source text;
BEGIN
    IF fn IS NULL THEN RETURN; END IF;
    SELECT prosrc INTO source FROM pg_proc WHERE oid = fn;
    IF position('{was}' in source) = 0 THEN RETURN; END IF;
    EXECUTE format(
        'CREATE OR REPLACE FUNCTION %s RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS %L',
        fn::text, replace(source, '{was}', '{becomes}')
    );
END $rewrite$
"""


def _rewrite(was: str, becomes: str) -> str:
    return REWRITE_SQL.format(function=FUNCTION, was=was, becomes=becomes)


def upgrade() -> None:
    for key, old, new in DESCRIPTIONS:
        op.execute(sa.text(UPDATE_SQL).bindparams(key=key, was=old, becomes=new))
    op.execute(_rewrite(OLD_HINT, NEW_HINT))


def downgrade() -> None:
    op.execute(_rewrite(NEW_HINT, OLD_HINT))
    for key, old, new in DESCRIPTIONS:
        op.execute(sa.text(UPDATE_SQL).bindparams(key=key, was=new, becomes=old))
