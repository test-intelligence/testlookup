"""A shell check that asks a program a question must read the whole answer.

``producer | grep -q X`` stops at the first match. A producer that still has lines to write then fails on the closed
pipe, and under ``set -o pipefail`` the check is false although X is there: ``make backup`` said that PostgreSQL was not
running. The stub programs here write the match first and the rest a moment later, as a slow program does.
"""
from __future__ import annotations

import re

import pytest

from tests.regression.test_compose_and_ops_deploy_gaps import ROOT, _run_with_stubs

pytestmark = pytest.mark.regression

_COMPOSE_PS = "#!/usr/bin/env bash\nset -e\necho postgres\nsleep 0.3\necho redis\necho backend\n"
_KUBECTL = r'''#!/usr/bin/env bash
set -e
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *"get deployment"*)   printf v0 ;;
  *"get pods"*"-o name"*) echo pod/a; sleep 0.3; echo pod/b; echo pod/c ;;
esac
'''


@pytest.mark.parametrize(("service", "answer"), [("postgres", "yes"), ("backend", "yes"), ("mongo", "no"), ("post", "no")])
def test_a_running_service_counts_as_running(tmp_path, service, answer):
    command = f"source scripts/ops/lib.sh; if service_running {service}; then echo yes; else echo no; fi"
    result = _run_with_stubs(tmp_path, {"docker": _COMPOSE_PS}, command, ROOT)
    assert result.stdout.split() == [answer], result.stderr


def test_the_cutover_waits_while_old_pods_are_listed(tmp_path):
    log = tmp_path / "kubectl.log"
    command = "bash scripts/prepare-live-fanout-cutover.sh testlookup"
    result = _run_with_stubs(tmp_path, {"kubectl": _KUBECTL}, command, ROOT, FAKE_LOG=log.as_posix())
    assert result.returncode == 0, result.stderr
    assert "wait --for=delete pod" in log.read_text(encoding="utf-8")


def test_no_shipped_script_asks_docker_or_kubectl_through_grep_q():
    asks = re.compile(r'(\bcompose\b|\bdocker\b|\$\{?KCLI\b|\bkubectl\b)[^|#\n]*\|\s*grep\s+-\w*q')
    found = [
        f"{path.relative_to(ROOT).as_posix()}:{number}"
        for path in sorted((ROOT / "scripts").rglob("*.sh"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if asks.search(line)
    ]
    assert found == [], "read to the end instead: | grep ... >/dev/null"
