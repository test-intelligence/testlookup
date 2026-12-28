"""A reviewer must be able to apply the exact accepted file without clobbering one."""

import os
import subprocess
from uuid import uuid4

import pytest

from app.services.pytest_delivery import Accepted


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
def test_patch_round_trips_through_git_and_cannot_overwrite(tmp_path, ending):
    path = "tests/group/test_discount.py"
    code = "def test_discount():\n    assert discount('£') == 5" + ending
    row = Accepted(uuid4(), uuid4(), "a" * 40, "b" * 40, path, code, ("M1",))
    patch = row.patch().encode()
    assert code not in repr(row)
    # Git's defaults, not this machine's settings: Git for Windows ships core.autocrlf=true, which
    # rewrites line endings as it applies a patch.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env |= {
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
    }

    def apply():
        return subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            input=patch,
            cwd=tmp_path,
            env=env,
            capture_output=True,
            check=False,
            timeout=10,
        )

    first = apply()
    assert first.returncode == 0, first.stderr
    assert (tmp_path / path).read_bytes() == code.encode()
    assert apply().returncode != 0
    assert (tmp_path / path).read_bytes() == code.encode()
