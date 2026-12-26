"""Run fixed, synthetic examples against a locally prepared, pinned image."""

import os

import pytest

from app.services.pytest_sandbox import DockerRunner, SandboxInput

IMAGE = os.environ.get("TESTLOOKUP_PYTEST_SANDBOX_IMAGE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not IMAGE, reason="prebuilt sandbox image required"),
]


@pytest.mark.parametrize(
    "content,outcome",
    [
        (
            "from cart import total\ndef test_total():\n    assert total()==3\n",
            "passed",
        ),
        (
            "from cart import total\ndef test_total():\n    assert total()==4\n",
            "failed",
        ),
        ("def test_bad(:\n", "not_checked"),
        ("import pytest\ndef test_skip():\n    pytest.skip()\n", "not_checked"),
        ("def test_noisy():\n    print('x'*100000)\n    assert True\n", "not_checked"),
        (
            """import os, pathlib, socket
def test_isolation():
    assert 'TESTLOOKUP_SENTINEL' not in os.environ
    assert os.geteuid() != 0
    assert {name for _,name in socket.if_nameindex()} <= {'lo'}
    assert not pathlib.Path('/var/run/docker.sock').exists()
    assert not pathlib.Path('/var/run/secrets/kubernetes.io').exists()
    assert not os.access('/tmp',os.W_OK)
    assert not os.access('/dev/shm',os.W_OK)
    assert os.access('/work',os.W_OK)
""",
            "passed",
        ),
    ],
)
async def test_live_sandbox(content, outcome, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_SENTINEL", "private")
    job = SandboxInput(
        {"cart.py": "def total(): return 3\n"}, "tests/test_cart.py", content
    )
    assert await DockerRunner(IMAGE).run(job) == outcome


@pytest.mark.parametrize("already_caught", [True, False])
async def test_detection_must_add_coverage_to_a_healthy_suite(already_caught):
    from app.services.pytest_quality import measure

    existing = "assert eligible(7)" if already_caught else "assert eligible(8)"
    job = SandboxInput(
        {
            "cart.py": "def eligible(value):\n    return value >= 7\n",
            "tests/test_known.py": "from cart import eligible\ndef test_known():\n    "
            + existing
            + "\n",
        },
        "tests/test_boundary.py",
        "from cart import eligible\ndef test_threshold():\n    assert eligible(7)\n",
        changed=(("cart.py", 2, "    return value >= 7"),),
    )
    evidence = await measure(job, DockerRunner(IMAGE))
    assert (
        evidence.test_name == "test_threshold"
        and evidence.class_name == "tests.test_boundary"
    )
    assert evidence.checks.caught == ["M1"]
    assert evidence.checks.additional == ([] if already_caught else ["M1"])
    assert evidence.checks.passed() is not already_caught


@pytest.mark.parametrize(
    "head,expected",
    [
        ("def eligible(value): return value > 7\n", True),
        ("def eligible(value): raise ValueError('invalid fixture')\n", False),
    ],
)
async def test_compare_repeated_assertion_with_base(head, expected, monkeypatch):
    from app.services import pytest_check_jobs, pytest_workspace
    from app.services.pytest_quality import measure
    from unittest.mock import AsyncMock
    from uuid import uuid4

    runner = DockerRunner(IMAGE)
    path = "tests/test_boundary.py"
    content = (
        "from cart import eligible\ndef test_threshold():\n    assert eligible(7)\n"
    )
    job = SandboxInput({"cart.py": head}, path, content)
    result = await measure(job, runner)
    assert result.repeated_failure is expected
    assert not result.checks.passed()
    if expected:
        base = SandboxInput(
            {"cart.py": "def eligible(value): return value >= 7\n"}, path, content
        )
        read = AsyncMock(return_value=base)
        monkeypatch.setattr(pytest_workspace, "prepare", read)
        attempt = pytest_workspace.Attempt(uuid4(), uuid4(), uuid4(), 1)
        assert (
            await pytest_check_jobs._compare_base(
                AsyncMock(), attempt, None, runner, result.test_name
            )
            == "passed"
        )
        assert read.await_args.kwargs["base"]
    else:
        assert result.checks.stability == "not_checked"


async def test_unrelated_collected_failure_is_not_a_possible_bug():
    from app.services.pytest_quality import measure

    job = SandboxInput(
        {"cart.py": "x=1\n"},
        "tests/test_cart.py",
        "from cart import x\ndef test_cart():\n    assert x == 1\nclass TestExtra:\n    def test_other(self): assert False\n",
    )
    result = await measure(job, DockerRunner(IMAGE))
    assert not result.repeated_failure and not result.checks.passed()
