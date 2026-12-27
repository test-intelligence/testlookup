"""Only the operator can select an execution runtime."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.services import pytest_dispatch as jobs, pytest_kubernetes, pytest_sandbox
from app.worker import pytest_jobs as worker

IMAGE = "sha256:" + "a" * 64


@pytest.mark.parametrize(
    "runtime,image,expected",
    [
        ("docker", IMAGE, pytest_sandbox.DockerRunner),
        (
            "kubernetes",
            "registry.example/org/img@" + IMAGE,
            pytest_kubernetes.KubernetesRunner,
        ),
        ("kubernetes", IMAGE, None),
        ("shell", IMAGE, None),
        ("docker", "repo/latest", None),
        ("", "", None),
    ],
)
def test_immutable_runtime_only(monkeypatch, runtime, image, expected):
    monkeypatch.setattr(settings, "PYTEST_SANDBOX_RUNTIME", runtime)
    monkeypatch.setattr(settings, "PYTEST_SANDBOX_IMAGE", image)
    assert jobs.configured() is (expected is not None)
    if expected:
        runner = worker.runner(SimpleNamespace(runtime=runtime, image=image))
        assert isinstance(runner, expected) and runner.image == image


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "generate", "revision": 1},
        {"action": "generate", "file_id": uuid4()},
        {"action": "recheck", "revision": True, "file_id": uuid4()},
        {"action": "recheck", "file_id": uuid4()},
        {"action": "generate", "user_id": uuid4()},
        {
            "action": "recheck",
            "revision": 1,
            "file_id": uuid4(),
            "checks": {"stability": "passed"},
        },
        {"action": "generate", "runtime": "docker"},
    ],
)
def test_no_execution_overrides_or_ambiguous_target(fields):
    with pytest.raises(ValidationError):
        jobs.Start.model_validate({"token": "a" * 64, **fields})
