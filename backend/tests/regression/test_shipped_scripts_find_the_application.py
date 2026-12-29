"""The scripts in ``backend/scripts`` start when they are run by path, as the docs and ``scripts/ops`` run them.

``python scripts/x.py`` puts ``scripts/`` on Python's path, not the folder that holds ``app``, and the image sets no
``PYTHONPATH``. ``lock_out_restored_accounts.py`` therefore ended with "No module named 'app'" after every
``make restore``; its status 1 read as "accounts are locked out", which they were not. ``verify_audit_seal.py`` never
started either.

Two scripts are fed on stdin instead (``python - < script``, with ``PYTHONPATH=/app`` in their usage lines). There is no
``__file__`` there, so they must not use it.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "backend" / "scripts"


def _lines(tree: ast.Module) -> tuple[list[int], list[int]]:
    """Where a script imports the application, and where it adds a folder to Python's path."""
    imports, paths = [], []
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
        if isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module or ""]
        if any(name.split(".")[0] == "app" for name in names):
            imports.append(node.lineno)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "sys.path.insert":
            paths.append(node.lineno)
    return imports, paths


def test_a_script_that_imports_the_application_says_where_it_is():
    checked, on_stdin, lost = 0, [], []
    for path in sorted(SCRIPTS.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if f"< backend/scripts/{path.name}" in source:
            assert "__file__" not in source, f"{path.name} is fed on stdin, where __file__ does not exist"
            on_stdin.append(path.name)
            continue
        imports, paths = _lines(ast.parse(source))
        checked += bool(imports)
        if imports and not (paths and min(paths) < min(imports)):
            lost.append(path.name)
    assert checked >= 10, "the check no longer sees the scripts"
    assert on_stdin == ["drop_dead_mongo_collections.py", "reconcile_legacy_suite_memberships.py"]
    assert lost == [], "run by path, these end with \"No module named 'app'\": add backend/ to sys.path before the import"


@pytest.mark.parametrize("command, says", [
    (["verify_audit_seal.py", "--help"], "--heads"),
    (["lock_out_restored_accounts.py"], "No erasure ledger entries: nothing to check."),
])
def test_it_starts_from_any_folder(command, says, tmp_path):
    env = {name: value for name, value in os.environ.items() if name not in {"PYTHONPATH", "ERASURE_LEDGER_DIR"}}
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / command[0]), *command[1:]],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stderr[-600:]
    assert says in done.stdout


def test_a_restore_tells_a_failed_check_from_accounts_to_erase_again():
    script = (SCRIPTS / "lock_out_restored_accounts.py").read_text(encoding="utf-8")
    restore = (ROOT / "scripts" / "ops" / "restore.sh").read_text(encoding="utf-8")
    assert "ERASE_AGAIN = 3" in script
    assert 'if [ "$LEDGER_STATUS" = "3" ]; then\n        ERASURES_TO_REPEAT=1' in restore
