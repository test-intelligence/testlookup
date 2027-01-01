"""A worker that has run no task still answers its scrape with the required series.

Found on a K3s deployment: two worker roles whose queues had seen no traffic
since they started returned an empty body from their metrics port. The rule
TestLookupRequiredTelemetryMissing (signal ``metric_registry``) needs
``testlookup_finalize_step_failures_total{step="suite_sync"}`` on every healthy
worker target, so it fired for both, for as long as they stayed idle.

The metric module was only imported by the first task's outcome hook. The check
runs in a fresh interpreter because this test process has already imported it.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

BACKEND = Path(__file__).resolve().parents[2]
REQUIRED = 'testlookup_finalize_step_failures_total{step="suite_sync"} 0.0'

PROBE = """
import os, sys
import app.worker.celery_app as worker
from celery.signals import worker_process_init

def exposition():
    from prometheus_client import CollectorRegistry, generate_latest, multiprocess
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return generate_latest(registry).decode()

mode = sys.argv[1]
if mode == "child_start":
    # What Celery does in each task child after fork, and nothing else. The
    # signal is sent, not the hook called, so a hook that is no longer
    # connected fails this test.
    worker_process_init.send(sender=None)
print("IMPORTED=" + str("app.core.metrics" in sys.modules))
print("FILES=" + str(len(os.listdir(os.environ["PROMETHEUS_MULTIPROC_DIR"]))))
print("BODY_START")
print(exposition())
"""


def _run(mode: str, directory: Path) -> str:
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(directory), "AI_OFFLINE_MODE": "true",
           "OTEL_TRACING_ENABLED": "false", "PROFILING_ENABLED": "false", "ERROR_TRACKING_ENABLED": "false"}
    done = subprocess.run([sys.executable, "-c", PROBE, mode], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


def test_a_worker_child_that_ran_no_task_exposes_the_required_series(tmp_path):
    out = _run("child_start", tmp_path)
    assert "IMPORTED=True" in out
    assert REQUIRED in out.split("BODY_START", 1)[1]


def test_without_the_child_start_hook_the_scrape_body_is_empty(tmp_path):
    """The control: importing the worker app alone publishes nothing.

    If this ever fails, something else now imports the metric module at worker
    import, and the test above no longer shows that the hook is what does it.
    """
    out = _run("import_only", tmp_path)
    assert "IMPORTED=False" in out
    assert "FILES=0" in out
    assert REQUIRED not in out

