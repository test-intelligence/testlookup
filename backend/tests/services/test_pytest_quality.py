"""Quality requires observations, never just fault generation or discovery."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.services import pytest_quality as q
from app.services.pytest_sandbox import SandboxInput

PATH = "cart.py"
JOB = SandboxInput(
    {
        PATH: "def total(x):\n    return x >= 4\n",
        "tests/test_known.py": "def test_known(): pass\n",
    },
    "tests/test_boundary.py",
    "def test_total():\n    assert total(4)\n",
    changed=((PATH, 2, "    return x >= 4"),),
)


@pytest.mark.parametrize(
    "code",
    [
        "pass",
        "assert True",
        "assert 1==1",
        "assert n==n",
        "assert value or True",
        "print('assert check()')",
        "return\n    assert check()",
        "if False:\n        assert check()",
    ],
)
def test_no_real_assertion(code):
    assert not q.identity(replace(JOB, content=f"def test_something():\n    {code}\n"))


def test_only_one_discoverable_test_and_allow_exception_checks():
    assert q.identity(JOB) == ("test_total", "tests.test_boundary")
    assert q.identity(
        replace(
            JOB,
            content="def test_err():\n    with pytest.raises(ValueError):\n        pay()",
        )
    )
    assert not q.identity(
        replace(JOB, content=JOB.content + "\ndef test_x(): assert pay()")
    )


def test_faults_are_exact_bounded_changed_lines_only():
    lines = ["# >= 1", "text='=='", "x = 9", "if False:", "    answer = 9 == 1"] + [
        "x = y >= 3"
    ] * 10
    files = {PATH: "\n".join(lines), "tests/test_known.py": "x = y > 1"}
    changed = [(PATH, i, s) for i, s in enumerate(lines, 1) if i != 6]
    changed.extend([("tests/test_known.py", 1, "x = y > 1"), (PATH, 7, "wrong")])
    faults = list(q.faults(replace(JOB, files=files, changed=tuple(changed))))
    assert len(faults) == q.MAX_FAULTS and faults[0].line == 8
    for index, item in enumerate(faults, 1):
        assert item.path == PATH and item.id == f"M{index}"
        assert item.text.splitlines()[item.line - 1] == "x = y > 3"
        assert sum(a != b for a, b in zip(item.text.splitlines(), lines)) == 1
    assert not list(q.faults(replace(JOB, changed=())))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "generated,existing,mutation,value",
    [
        ("failed", "passed", "passed", "passed"),
        ("failed", "failed", "passed", "failed"),
        ("passed", "passed", "failed", "failed"),
        ("not_checked", "passed", "not_checked", "not_checked"),
        ("failed", "not_checked", "not_checked", "not_checked"),
    ],
)
async def test_compare_identical_fault_and_require_new_detection(
    generated, existing, mutation, value
):
    runner = AsyncMock()
    runner.run.side_effect = ["passed"] * 7 + [generated, existing]
    evidence = await q.measure(JOB, runner)
    results = evidence.checks
    assert results.discovery == results.stability == "passed"
    assert results.mutation == mutation and results.added_value == value
    assert results.additional == (["M1"] if value == "passed" else [])
    assert results.missed == (["M1"] if generated == "passed" else [])
    calls = runner.run.await_args_list
    assert calls[0].kwargs["collect"]
    assert {c.kwargs["seed"] for c in calls[1:4]} == {0, 1, 2}
    assert all(c.args[0].with_suite for c in calls[5:7])
    assert calls[7].args[0] == calls[8].args[0] and calls[8].kwargs["existing_only"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "observed,state,repeat",
    [
        (["failed"] * 3, "failed", True),
        (["passed", "failed", "passed"], "failed", False),
        (["failed", "not_checked", "failed"], "not_checked", False),
        (["passed"] * 3 + ["failed"], "not_checked", False),
        (["passed"] * 4 + ["failed"], "failed", False),
    ],
)
async def test_unavailable_suite_and_nonrepeatable_tests_never_reach_review(
    observed, state, repeat
):
    runner = AsyncMock()
    runner.run.side_effect = ["passed"] + observed
    evidence = await q.measure(JOB, runner)
    assert evidence.checks.stability == state
    assert evidence.repeated_failure is repeat and not evidence.checks.passed()


@pytest.mark.asyncio
async def test_abstain_on_missing_faults_or_timeout():
    runner = AsyncMock()
    runner.run.return_value = "passed"
    assert (
        await q.measure(replace(JOB, changed=()), runner)
    ).checks.mutation == "not_checked"
    runner.run.side_effect = TimeoutError
    assert (await q.measure(JOB, runner)).checks.discovery == "not_checked"
