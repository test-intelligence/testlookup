"""Ended children leave their totals, not their files (issue 1008); an idle worker still answers (issue 1026)."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import threading

import pytest

pytest.importorskip("prometheus_client")

from app.worker import metric_files  # noqa: E402

pytestmark = pytest.mark.regression
BACKEND = Path(__file__).resolve().parents[2]

CHILD = """
import sys
from prometheus_client import Counter, Gauge, Histogram
n = int(sys.argv[1])
Counter("jobs", "Jobs", ["queue"]).labels(queue="ai").inc(n)
seconds = Histogram("job_seconds", "Time", buckets=(1, 5))
seconds.observe(0.5); seconds.observe(3)
Gauge("last_job", "Latest", multiprocess_mode="mostrecent").set(n)
Gauge("biggest_job", "Largest", multiprocess_mode="max").set(n)
Gauge("smallest_job", "Smallest", multiprocess_mode="min").set(n)
Gauge("all_jobs", "Sum", multiprocess_mode="sum").set(n)
"""


def _child(folder: Path, n: int) -> None:
    subprocess.run([sys.executable, "-c", CHILD, str(n)], check=True, timeout=60,
                   env={**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(folder)})


def _scrape(folder: Path) -> dict[str, float]:
    from prometheus_client import CollectorRegistry, generate_latest

    registry = CollectorRegistry()
    metric_files.WorkerCollector(registry, str(folder))
    lines = generate_latest(registry).decode().splitlines()
    return {line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1]) for line in lines if not line.startswith("#")}


@pytest.fixture
def ended(monkeypatch):
    """Every child process here has ended. Windows cannot ask, so it is told."""
    monkeypatch.setattr(metric_files, "process_is_gone", lambda _pid: True)
    monkeypatch.setattr(metric_files.os, "name", "posix")


def test_many_ended_children_leave_the_same_totals_in_a_few_files(tmp_path, ended):
    for n in range(1, 7):
        _child(tmp_path, n)
        before = _scrape(tmp_path)
        metric_files.fold_ended_children(tmp_path)
        assert _scrape(tmp_path) == before
    assert before['jobs_total{queue="ai"}'] == 21
    assert before["job_seconds_count"] == 12 and before['job_seconds_bucket{le="1.0"}'] == 6
    assert (before["last_job"], before["biggest_job"], before["smallest_job"], before["all_jobs"]) == (6, 6, 1, 21)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "counter_ended.db", "gauge_max_ended.db", "gauge_min_ended.db", "gauge_mostrecent_ended.db",
        "gauge_sum_ended.db", "histogram_ended.db"]


def test_a_scrape_during_a_fold_counts_nothing_twice(tmp_path, ended, monkeypatch):
    _child(tmp_path, 4)
    halfway, go_on, seen = threading.Event(), threading.Event(), []
    fold = metric_files._fold

    def slow(kind, taken, target):
        fold(kind, taken, target)  # written to the total, its own file not yet removed
        halfway.set()
        assert go_on.wait(10)

    monkeypatch.setattr(metric_files, "_fold", slow)
    folding = threading.Thread(target=metric_files.fold_ended_children, args=(tmp_path,))
    folding.start()
    assert halfway.wait(10)
    reading = threading.Thread(target=lambda: seen.append(_scrape(tmp_path)))
    reading.start()
    reading.join(0.3)
    assert not seen, "the scrape did not wait for the fold"
    go_on.set()
    folding.join(20)
    reading.join(20)
    assert seen[0]['jobs_total{queue="ai"}'] == 4 and seen[0]["job_seconds_count"] == 2


def test_a_file_that_cannot_be_read_and_a_live_child_are_left_alone(tmp_path, ended, monkeypatch):
    (tmp_path / "counter_100.db").write_bytes(b"damaged file")
    (tmp_path / "counter_200.db").write_bytes(b"of a live child")
    (tmp_path / "gauge_all_100.db").write_bytes(b"per process")
    monkeypatch.setattr(metric_files, "process_is_gone", lambda pid: pid != 200)
    assert metric_files.fold_ended_children(tmp_path) == 0
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {
        "counter_100.db": b"damaged file", "counter_200.db": b"of a live child", "gauge_all_100.db": b"per process"}


@pytest.mark.parametrize("answer,gone", [
    (ProcessLookupError(), True), (PermissionError(), False), (OSError(), False), (OverflowError(), False), (None, False)])
def test_only_a_definite_answer_means_that_a_child_has_ended(monkeypatch, answer, gone):
    def probe(_pid, _signal):
        if answer is not None:
            raise answer

    monkeypatch.setattr(metric_files.os, "kill", probe)
    assert metric_files.process_is_gone(5) is gone


@pytest.mark.skipif(os.name != "posix", reason="asks the kernel about real processes")
def test_the_guard_keeps_a_worker_whose_children_come_and_go(tmp_path, monkeypatch):
    from app.worker import celery_app

    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    monkeypatch.setenv("WORKER_METRICS_MAX_FILES", "12")
    stopped: list[int] = []
    real_kill = os.kill
    monkeypatch.setattr(os, "kill", lambda pid, sent: stopped.append(sent) if sent else real_kill(pid, 0))
    rounds = iter(range(1, 6))

    class Done(Exception):
        pass

    class Pause:
        def wait(self, _seconds):
            n = next(rounds, None)
            if n is None:
                raise Done
            _child(tmp_path, n)
            _child(tmp_path, n)

    class Inline:
        def __init__(self, *, target, **_kwargs):
            self.start = target

    monkeypatch.setattr(threading, "Event", Pause)
    monkeypatch.setattr(threading, "Thread", Inline)
    with pytest.raises(Done):
        celery_app._start_metrics_file_guard()
    assert not stopped and len(list(tmp_path.glob("*.db"))) == 6
    assert _scrape(tmp_path)['jobs_total{queue="ai"}'] == 30


IDLE = """
import re, socket, urllib.request, os
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0)); port = probe.getsockname()[1]
os.environ["WORKER_METRICS_PORT"] = str(port)
from app.worker import celery_app
celery_app._start_metrics_server()
print(urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=10).read().decode())
"""


def test_a_worker_that_has_run_no_task_exposes_the_required_series(tmp_path):
    answer = subprocess.run([sys.executable, "-c", IDLE], cwd=BACKEND, capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path)})
    assert answer.returncode == 0, answer.stderr[-2000:]
    assert 'testlookup_finalize_step_failures_total{step="suite_sync"} 0.0' in answer.stdout
    # What the alert asks every healthy worker for is that series.
    rules = (BACKEND.parent / "infra/monitoring/prometheus-rules/testlookup-alerts.yml").read_text(encoding="utf-8")
    alert = rules.split("TestLookupRequiredTelemetryMissing", 1)[1].split("- alert:", 1)[0]
    assert re.search(r"testlookup_finalize_step_failures_total", alert)
