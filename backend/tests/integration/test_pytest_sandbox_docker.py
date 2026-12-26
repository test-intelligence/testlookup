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
