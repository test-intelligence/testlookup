"""Four bounded checks. Mutated text runs only through the isolated runner."""

from __future__ import annotations

import ast
import asyncio
import io
import re
import tokenize
from dataclasses import dataclass, field, replace
from typing import Iterator

from app.services.generated_test_files import CheckResults
from app.services.pytest_sandbox import Runner, SandboxInput, UnsafeWorkspace

REPEATS = 3
MAX_FAULTS = 4
MAX_SECONDS = 600
_FLIP = {
    "==": "!=",
    "!=": "==",
    ">=": ">",
    "<=": "<",
    ">": ">=",
    "<": "<=",
    "True": "False",
    "False": "True",
}


@dataclass(frozen=True, slots=True)
class Fault:
    id: str
    path: str
    line: int
    text: str = field(repr=False)


def _meaningful(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Compare) and all(
        ast.dump(expr.left) == ast.dump(other) for other in expr.comparators
    ):
        return False
    if isinstance(expr, ast.BoolOp) and any(
        isinstance(item, ast.Constant)
        and (
            (isinstance(expr.op, ast.Or) and bool(item.value))
            or (isinstance(expr.op, ast.And) and not item.value)
        )
        for item in expr.values
    ):
        return False
    return any(
        isinstance(item, (ast.Call, ast.Name, ast.Attribute, ast.Subscript))
        for item in ast.walk(expr)
    )


def identity(job: SandboxInput) -> tuple[str, str] | None:
    """Only one ordinary test, with an actual assertion in its own body."""
    try:
        tree = ast.parse(job.content)
    except ValueError, SyntaxError, RecursionError:
        return None
    tests = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]
    if (
        len(tests) != 1
        or tests[0].decorator_list
        or not re.fullmatch("test_[a-zA-Z0-9_]{1,180}", tests[0].name)
    ):
        return None
    func = tests[0]
    for stmt in func.body:
        if isinstance(stmt, (ast.Return, ast.Raise)):
            break
        if isinstance(stmt, ast.Assert) and _meaningful(stmt.test):
            return func.name, job.target[:-3].replace("/", ".")
        if (
            isinstance(stmt, ast.With)
            and any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr == "raises"
                and isinstance(item.context_expr.func.value, ast.Name)
                and item.context_expr.func.value.id == "pytest"
                for item in stmt.items
            )
            and any(
                isinstance(child, ast.Call)
                for part in stmt.body
                for child in ast.walk(part)
            )
        ):
            return func.name, job.target[:-3].replace("/", ".")
    return None


def faults(job: SandboxInput, *, limit: int = MAX_FAULTS) -> Iterator[Fault]:
    """One lexical edit per changed executable line. Never edit tests or string data."""
    changes: dict[str, dict[int, str]] = {}
    for path, line, text in job.changed:
        parts = path.split("/")
        if (
            path not in job.files
            or not path.endswith(".py")
            or "tests" in parts
            or parts[-1].startswith("test_")
            or parts[-1] in {"setup.py", "conftest.py"}
            or parts[-1].endswith("_test.py")
        ):
            continue
        changes.setdefault(path, {})[line] = text
    count = 0
    for path, added in sorted(changes.items()):
        body = job.files[path]
        lines = body.splitlines(keepends=True)
        try:
            tree = ast.parse(body)
            # Leave out clearly unreachable code, literal declarations, comments
            # and docstrings. The surviving faults still need empirical checks.
            excluded = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.If) and isinstance(node.test, ast.Constant):
                    excluded.add(node.lineno)
                    for dead in node.orelse if node.test.value else node.body:
                        excluded.update(
                            range(dead.lineno, (dead.end_lineno or dead.lineno) + 1)
                        )
            previous = ""
            for token in tokenize.generate_tokens(io.StringIO(body).readline):
                line, col = token.start
                word = token.string
                flip = None
                if token.type in (tokenize.OP, tokenize.NAME):
                    flip = _FLIP.get(word)
                elif (
                    previous == "return"
                    and token.type == tokenize.NUMBER
                    and re.fullmatch(r"[0-9]{1,9}", word)
                ):
                    flip = str(int(word) + 1)
                previous = word
                if (
                    not flip
                    or line not in added
                    or line in excluded
                    or line > len(lines)
                    or lines[line - 1].rstrip("\r\n") != added[line]
                ):
                    continue
                if count >= min(MAX_FAULTS, limit):
                    return
                changed = lines.copy()
                original = lines[line - 1]
                changed[line - 1] = original[:col] + flip + original[token.end[1] :]
                excluded.add(line)
                count += 1
                yield Fault(f"M{count}", path, line, "".join(changed))
        except SyntaxError, ValueError, RecursionError, tokenize.TokenError:
            continue


@dataclass(frozen=True, slots=True)
class Evidence:
    checks: CheckResults
    test_name: str = ""
    class_name: str = ""
    repeated_failure: bool = False


async def _measure(job: SandboxInput, runner: Runner) -> Evidence:
    job.packet()
    ident = identity(job)
    if not ident:
        return Evidence(CheckResults(discovery="failed"))
    job = replace(job, expected_name=ident[0])
    found = await runner.run(job, collect=True)
    if found != "passed":
        return Evidence(CheckResults(discovery=found))
    result = CheckResults(discovery="passed")
    trials = [await runner.run(job, seed=i) for i in range(REPEATS)]
    if "not_checked" in trials:
        return Evidence(result)
    if "failed" in trials:
        result.stability = "failed"
        return Evidence(
            result, *ident, repeated_failure=all(v == "failed" for v in trials)
        )
    # Establish a healthy comparison suite before claiming additional value.
    if await runner.run(job, existing_only=True) != "passed":
        return Evidence(result)
    for seed in (17, 42):
        combined = await runner.run(replace(job, with_suite=True), seed=seed)
        if combined != "passed":
            result.stability = combined
            return Evidence(result)
    result.stability = "passed"
    candidates = list(faults(job))
    if not candidates:
        return Evidence(result)
    checked = True
    for fault in candidates:
        changed = replace(job, files=job.files | {fault.path: fault.text})
        fresh = await runner.run(changed)
        existing = await runner.run(changed, existing_only=True)
        if fresh == "failed":
            result.caught.append(fault.id)
            if existing == "passed":
                result.additional.append(fault.id)
        elif fresh == "passed":
            result.missed.append(fault.id)
        if "not_checked" in (fresh, existing):
            checked = False
    if checked:
        result.mutation = "passed" if result.caught else "failed"
        result.added_value = "passed" if result.additional else "failed"
    return Evidence(result, *ident)


async def measure(job: SandboxInput, runner: Runner) -> Evidence:
    try:
        async with asyncio.timeout(MAX_SECONDS):
            return await _measure(job, runner)
    except TimeoutError, UnsafeWorkspace, OSError:
        return Evidence(CheckResults())
