"""Migration 0324: three stored texts name the Admin menu as the screen does. No database.

The texts were written by 0251, 0267 and 0314 ("Settings > Storage", "Settings > AI agents",
"Settings > Audit"). 0324 rewrites each only while it is still the old text, and its downgrade
puts the old text back only while the new one is still there. Pinned here:

* the chain (0324 follows this tree's head and is the only head) and no application import;
* every "old" text is, word for word, what the old migration wrote (read from those files);
* every "new" text names a path that is in the app's own menu files (``scripts/check_doc_menu_paths.py``),
  and the old ones are refused by the same check;
* the statements: an UPDATE per flag bound by key AND the text it replaces; the function is replaced
  only when its stored source holds the sentence, and only that sentence changes.

The same steps on real PostgreSQL are in ``tests/integration/test_migration_0324_postgres.py``.
"""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND / "migrations" / "versions"
MIGRATION = VERSIONS / "0324_stored_texts_name_the_admin_menu.py"
CHECK_SCRIPT = BACKEND.parent / "scripts" / "check_doc_menu_paths.py"

NEW_PATHS = {
    "suite_membership_legacy_writes": "Admin → System → Data & storage",
    "agent_principals": "Admin → AI → AI agents",
    "hint": "Admin > Security & access > Audit dashboard",
}


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass in the check script looks its module up
    spec.loader.exec_module(module)
    return module


def _migration(prefix: str = "0324"):
    return _load(next(VERSIONS.glob(f"{prefix}_*.py")), f"migration_{prefix}_for_0324")


def _revisions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for path in VERSIONS.glob("*.py"):
        values: dict[str, object] = {}
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in {"revision", "down_revision"} and isinstance(node.value, ast.Constant):
                    values[node.targets[0].id] = node.value.value
        if "revision" in values:
            out[str(values["revision"])] = values.get("down_revision")  # type: ignore[assignment]
    return out


def _bound(clause) -> dict[str, object]:
    return {name: bp.value for name, bp in clause._bindparams.items()}


def _sent(step: str) -> list:
    migration = _migration()
    migration.op = MagicMock()
    getattr(migration, step)()
    return [call.args[0] for call in migration.op.execute.call_args_list]


# ── the chain ────────────────────────────────────────────────────────────────


def test_it_is_the_only_head_and_forks_nothing():
    migration = _migration()
    revisions = _revisions()
    assert migration.revision == "0324" and revisions["0324"] == migration.down_revision
    assert "Revision ID: 0324" in migration.__doc__ and f"Revises: {migration.down_revision}" in migration.__doc__
    parents = [p for p in revisions.values() if p]
    assert migration.down_revision in revisions
    assert parents.count(migration.down_revision) == 1, "another migration already follows its parent"
    heads = sorted(r for r in revisions if r not in set(parents))
    assert heads == ["0324"], heads


def test_it_imports_no_application_code_and_seeds_no_flag():
    source = MIGRATION.read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    modules += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [m for m in modules if m == "app" or m.startswith("app.")], modules
    assert "_FLAGS" not in source.replace("``_FLAGS``", ""), "the flag catalogue guard would read it as a seed"
    assert "INSERT" not in source and "DELETE" not in source


# ── the texts ────────────────────────────────────────────────────────────────


def test_each_old_text_is_what_the_old_migration_wrote():
    migration = _migration()
    written = dict(_migration("0251")._FLAGS) | dict(_migration("0267")._FLAGS)
    assert {key: old for key, old, _new in migration.DESCRIPTIONS} == written
    check = _migration("0314").CHECK
    assert check.count(f"HINT = '{migration.OLD_HINT}';") == 1
    assert migration.FUNCTION == _migration("0314").FUNCTION


def test_each_new_text_differs_from_the_old_in_the_menu_path_alone():
    migration = _migration()
    old_paths = {"suite_membership_legacy_writes": "Settings > Storage", "agent_principals": "Settings > AI agents"}
    for key, old, new in migration.DESCRIPTIONS:
        assert old.count(old_paths[key]) == 1
        assert new == old.replace(old_paths[key], NEW_PATHS[key])
    assert migration.NEW_HINT == migration.OLD_HINT.replace("Settings > Audit", NEW_PATHS["hint"])
    assert migration.OLD_HINT.count("Settings > Audit") == 1


def test_the_new_paths_are_on_screen_and_the_old_ones_are_not():
    check = _load(CHECK_SCRIPT, "check_doc_menu_paths_for_0324")
    menu = check.load_menu()
    migration = _migration()
    new_texts = [new for _key, _old, new in migration.DESCRIPTIONS] + [migration.NEW_HINT]
    old_texts = [old for _key, old, _new in migration.DESCRIPTIONS] + [migration.OLD_HINT]
    for text in new_texts:
        found = check.scan_line(text, menu, product=True)
        assert len(found) == 1 and found[0][1] is None, (text, found)
    for text in old_texts:
        found = check.scan_line(text, menu, product=True)
        assert found and all(problem for _path, problem in found), (text, found)


def test_the_hint_can_be_written_in_any_database_and_inside_a_quoted_literal():
    migration = _migration()
    # A PostgreSQL message is read in psql and in logs: ">" as the command line writes the path.
    assert migration.NEW_HINT.isascii() and migration.OLD_HINT.isascii()
    for text in (migration.OLD_HINT, migration.NEW_HINT):
        assert "'" not in text and "{" not in text and "$" not in text and "%" not in text and ":" not in text


# ── the statements ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("step", "was", "becomes"), [("upgrade", 1, 2), ("downgrade", 2, 1)])
def test_a_description_is_rewritten_only_while_it_is_still_the_text_it_replaces(step, was, becomes):
    migration = _migration()
    updates = [s for s in _sent(step) if not isinstance(s, str)]
    assert [str(s) for s in updates] == [
        "UPDATE feature_flags SET description = :becomes WHERE key = :key AND description = :was"
    ] * 2
    assert [_bound(s) for s in updates] == [
        {"key": row[0], "was": row[was], "becomes": row[becomes]} for row in migration.DESCRIPTIONS
    ]
    assert "updated_at" not in migration.UPDATE_SQL, "0251 and 0267 know their untouched rows by it"


@pytest.mark.parametrize(("step", "was", "becomes"), [
    ("upgrade", "OLD_HINT", "NEW_HINT"), ("downgrade", "NEW_HINT", "OLD_HINT"),
])
def test_the_function_is_replaced_only_when_its_source_holds_the_sentence(step, was, becomes):
    migration = _migration()
    blocks = [s for s in _sent(step) if isinstance(s, str)]
    assert len(blocks) == 1
    sql = " ".join(blocks[0].split())
    old, new = getattr(migration, was), getattr(migration, becomes)
    assert "to_regprocedure('audit_protection_check()')" in sql and "IF fn IS NULL THEN RETURN; END IF;" in sql
    assert f"IF position('{old}' in source) = 0 THEN RETURN; END IF;" in sql
    assert f"replace(source, '{old}', '{new}')" in sql
    # The header 0314 gave the function, so nothing but the sentence changes.
    header = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"
    assert header in sql and header in " ".join(_migration("0314").CHECK.split())
    assert "TRIGGER " not in sql.upper().replace("RETURNS TRIGGER", ""), "the triggers stay as they are"


def test_downgrade_is_upgrade_backwards():
    up, down = _sent("upgrade"), _sent("downgrade")
    assert isinstance(up[-1], str) and isinstance(down[0], str), "the function last on the way up, first on the way down"
    assert len(up) == len(down) == 3
