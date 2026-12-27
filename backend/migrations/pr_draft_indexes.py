"""Catalog checks for the simple btree indexes in 0292–0295 and 0304.

The concurrent build can commit before Alembic advances its revision. A retry
must keep a completed build, remove an invalid one and never drop another
table's index. The migration files own all DDL and autocommit boundaries.
"""

from alembic import op
import sqlalchemy as sa


def stale_index(table: str, index: str, definition: str, *, unique: bool = False) -> str | None:
    if op.get_context().as_sql:
        # No catalog in offline mode. Rebuild instead of trusting IF NOT EXISTS.
        return index
    row = op.get_bind().execute(
        sa.text(
            """
            SELECT format('%I.%I', n.nspname, c.relname) AS name,
                   format('%I.%I', n.nspname, t.relname) AS target,
                   i.indrelid = t.oid AS on_table, i.indisvalid AS valid,
                   pg_get_indexdef(i.indexrelid) AS definition
            FROM pg_class t
            JOIN pg_class c ON c.relnamespace = t.relnamespace AND c.relname = :index
            JOIN pg_namespace n ON n.oid = t.relnamespace
            LEFT JOIN pg_index i ON i.indexrelid = c.oid
            WHERE t.oid = CAST(:table AS regclass)
            """
        ),
        {"index": index, "table": table},
    ).first()
    if row is None:
        return None
    if not row.on_table:
        raise RuntimeError(f"{row.name} exists but is not an index on {row.target}")
    # All five definitions use PostgreSQL's rendering (including parentheses).
    kind = "UNIQUE INDEX" if unique else "INDEX"
    expected = f"CREATE {kind} {index} ON {row.target} USING btree {definition}"
    return None if row.valid and row.definition == expected else row.name
