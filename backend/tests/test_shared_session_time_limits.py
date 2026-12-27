"""A client-side time limit must not cut off a statement on a session its caller goes on using.

``asyncio.timeout`` and ``asyncio.wait_for`` stop a query by cancelling the coroutine. That closes the
connection, and the caller's transaction is lost with it: the next statement fails with
``PendingRollbackError``. An optional pipeline event did this to the work it reported on. Limit such a
statement in PostgreSQL (``statement_timeout`` in a savepoint), or open a session of your own.
"""
from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
_SESSION_NAMES = {"db", "session", "conn", "connection"}
_SESSION_TYPES = ("AsyncSession", "AsyncConnection")

#: Function -> why it may.
ALLOWED = {
    "routers/run_compare.py::_generate_ai_report": "rolls the request's session back before it uses it again",
}


def _given_sessions(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    arguments = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
    typed = {
        a.arg for a in arguments
        if a.annotation is not None
        and any(kind in ast.unparse(a.annotation) for kind in _SESSION_TYPES)
        and "sessionmaker" not in ast.unparse(a.annotation)
    }
    return typed | ({a.arg for a in arguments} & _SESSION_NAMES)


def _limited(node: ast.AST) -> list[ast.AST]:
    """What a time limit covers: the block of ``asyncio.timeout``, the awaited argument of ``wait_for``."""
    if isinstance(node, ast.AsyncWith) and any("asyncio.timeout" in ast.unparse(i.context_expr) for i in node.items):
        return [*(i.context_expr for i in node.items), *node.body]
    if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("wait_for"):
        return list(node.args[:1])
    return []


def _scan(source: str) -> tuple[int, set[str]]:
    """The number of time limits, and the functions where one covers a session they were given."""
    limits, found = 0, set()

    def walk(node: ast.AST, given: set[str], owner: str) -> None:
        nonlocal limits
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            given, owner = given | _given_sessions(node), node.name
        covered = _limited(node)
        limits += bool(covered)
        names = {n.id for part in covered for n in ast.walk(part) if isinstance(n, ast.Name)}
        if names & given:
            found.add(owner)
        for child in ast.iter_child_nodes(node):
            walk(child, given, owner)

    walk(ast.parse(source), set(), "<module>")
    return limits, found


def test_no_time_limit_covers_a_session_the_caller_goes_on_using():
    limits, found = 0, set()
    for path in sorted(APP.rglob("*.py")):
        count, functions = _scan(path.read_text(encoding="utf-8"))
        limits += count
        found |= {f"{path.relative_to(APP).as_posix()}::{name}" for name in functions}
    assert limits >= 90, f"only {limits} time limits seen: the scan no longer recognises them"
    assert found == set(ALLOWED)


def test_the_scan_tells_a_borrowed_session_from_an_owned_one():
    borrowed = """
async def by_block(db):
    async with asyncio.timeout(2):
        async with db.begin_nested():
            await db.execute(query)

async def by_call(work: AsyncSession):
    await asyncio.wait_for(work.execute(query), timeout=2)
"""
    owned = """
async def own(sessions: async_sessionmaker[AsyncSession]):
    async with asyncio.timeout(2):
        async with sessions() as db:
            await db.execute(query)

async def other_work(db):
    async with asyncio.timeout(2):
        await redis.get(key)
    await db.execute(query)
"""
    assert _scan(borrowed) == (2, {"by_block", "by_call"})
    assert _scan(owned) == (2, set())
