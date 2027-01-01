"""A worker told to stop while it starts must stop (issue 1006).

Linux discards a SIGTERM sent to PID 1 of a container while its action is the
default, so the worker ran on, consuming, until the kubelet killed it 16 to 31
minutes later. The native cases start the launcher as PID 1 of a PID namespace.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest
import yaml

from app.worker import worker_process as lifecycle

pytestmark = pytest.mark.regression
REPO = Path(__file__).resolve().parents[3]
HELPER = REPO / "backend" / "app" / "worker" / "worker_process.py"

FIXTURE = '''
import os, time
from pathlib import Path
from celery import Celery, signals
import worker_process as lifecycle

root = Path(os.environ["EARLY_STOP_DIR"])
(root / "importing").write_text("x")
lifecycle.accept_stop_signal()
(root / "accepted").write_text("x")
time.sleep(float(os.environ["EARLY_STOP_IMPORT_SECONDS"]))
(root / "imported").write_text("x")
app = Celery("early-stop", broker="memory://", backend="cache+memory://")

@signals.worker_ready.connect(weak=False)
def ready(**kwargs):
    (root / "consuming").write_text("x")

@signals.worker_shutdown.connect(weak=False)
def stopped(**kwargs):
    (root / "warm-shutdown").write_text("x")
'''


def _namespace() -> list[str] | None:
    """How to start a program as PID 1 here, or None."""
    if sys.platform != "linux" or shutil.which("unshare") is None:
        return None
    for prefix in ([], ["sudo", "-n"]):
        argv = [*prefix, "unshare", "--pid", "--fork", "--mount-proc"]
        try:
            if subprocess.run([*argv, "true"], capture_output=True, timeout=10).returncode == 0:
                return argv
        except OSError:
            continue
    return None


@pytest.fixture(scope="module")
def as_pid_one() -> list[str]:
    pytest.importorskip("celery")
    argv = _namespace()
    if argv is None:
        pytest.skip("needs Linux and the right to make a PID namespace")
    return argv


def _wait(predicate, seconds: float) -> bool:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class _Worker:
    def __init__(self, namespace: list[str], root: Path, import_seconds: float) -> None:
        (root / "early_stop_fixture.py").write_text(FIXTURE, encoding="utf-8")
        self.root = root
        settings = {
            "PATH": os.environ["PATH"], "PYTHONPATH": f"{root}{os.pathsep}{HELPER.parent}", "HOME": str(root),
            "EARLY_STOP_DIR": str(root), "EARLY_STOP_IMPORT_SECONDS": str(import_seconds), "C_FORCE_ROOT": "1",
        }
        # The ready file and its owner are fixed names in /tmp: give each worker its own /tmp.
        launch = ('mount -t tmpfs early-stop /tmp && exec "$@"' if not str(root).startswith("/tmp")
                  else 'rm -f /tmp/celery-worker-ready*; exec "$@"')
        self.process = subprocess.Popen(
            [*namespace, "env", "-i", *(f"{k}={v}" for k, v in settings.items()), "sh", "-c", launch, "sh",
             sys.executable, str(HELPER), "celery", "-A", "early_stop_fixture:app", "worker", "--pool=solo",
             "--loglevel=WARNING", "--without-gossip", "--without-mingle", "--without-heartbeat"],
            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.sudo = namespace[:2] if namespace[0] == "sudo" else []

    def pid(self) -> int:
        """The host's number for the worker, which is PID 1 inside."""
        found: list[int] = []

        def look() -> bool:
            for status in Path("/proc").glob("[0-9]*/status"):
                try:
                    fields = dict(line.split(":\t", 1) for line in status.read_text().splitlines() if ":\t" in line)
                    command = (status.parent / "cmdline").read_bytes()
                except OSError:
                    continue
                numbers = fields.get("NSpid", "").split()
                if (len(numbers) > 1 and numbers[-1] == "1" and b"early_stop_fixture:app" in command
                        and not command.startswith(b"sh\0")):
                    found.append(int(numbers[0]))
            return bool(found)

        assert _wait(look, 10), "the worker did not start"
        return found[0]

    def stop(self, pid: int, name: str = "TERM") -> None:
        subprocess.run([*self.sudo, "sh", "-c", f"kill -{name} {pid}"], check=True, timeout=10)

    def has(self, mark: str) -> bool:
        return (self.root / mark).exists()


@pytest.fixture
def start(as_pid_one, tmp_path):
    workers: list[tuple[_Worker, int]] = []

    def begin(import_seconds: float) -> tuple[_Worker, int]:
        worker = _Worker(as_pid_one, tmp_path, import_seconds)
        workers.append((worker, worker.pid()))
        return workers[-1]

    yield begin
    for worker, pid in workers:
        if worker.process.poll() is None:
            worker.stop(pid, "KILL")
            worker.process.wait(timeout=10)


@pytest.mark.parametrize("when", ["before_the_application_loads", "while_the_tasks_load"])
def test_a_worker_told_to_stop_while_it_starts_never_consumes(start, when):
    worker, pid = start(import_seconds=4)
    if when == "while_the_tasks_load":
        assert _wait(lambda: worker.has("accepted"), 20)
    else:
        # Wait only until the launcher is past the interpreter's own start.
        held = Path(f"/proc/{pid}/status")
        bit = 1 << (signal.SIGTERM - 1)
        assert _wait(lambda: any(int(line.split()[1], 16) & bit for line in held.read_text().splitlines()
                                 if line.startswith("SigBlk")), 10), "the launcher does not hold SIGTERM"
        assert not worker.has("accepted")
    worker.stop(pid)
    worker.process.wait(timeout=20)
    assert not worker.has("imported") and not worker.has("consuming")


def test_a_worker_that_is_up_still_shuts_down_warm(start):
    worker, pid = start(import_seconds=0)
    assert _wait(lambda: worker.has("consuming"), 30)
    worker.stop(pid)
    assert worker.process.wait(timeout=20) == 0
    assert worker.has("warm-shutdown")


@pytest.fixture
def unheld_signal():
    """SIGTERM not blocked, and the mask and handler as they were afterwards."""
    if not hasattr(signal, "pthread_sigmask"):
        pytest.skip("POSIX signals")
    before = signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
    old = signal.signal(signal.SIGTERM, lambda *_: None)
    yield
    signal.pthread_sigmask(signal.SIG_SETMASK, before)
    signal.signal(signal.SIGTERM, old)


def test_the_launcher_holds_the_signal_and_stops_before_celery(monkeypatch, unheld_signal):
    # To this thread: another thread of the test process would take one sent to the process. The launcher has one.
    monkeypatch.setattr(lifecycle, "prepare_startup",
                        lambda **_: signal.pthread_kill(threading.get_ident(), signal.SIGTERM))
    monkeypatch.setattr(lifecycle.os, "execvpe", lambda *_: pytest.fail("Celery was started"))
    assert lifecycle.main(["celery", "worker"]) == 128 + signal.SIGTERM
    assert lifecycle.stop_signal_waiting()


def test_only_the_launched_worker_takes_the_signal(monkeypatch, unheld_signal):
    old = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(lifecycle, "prepared", lambda *_: False)
    assert not lifecycle.accept_stop_signal()  # the API imports the same module
    monkeypatch.setattr(lifecycle, "prepared", lambda *_: True)
    assert not lifecycle.accept_stop_signal()  # nothing was held
    assert signal.getsignal(signal.SIGTERM) is old


def test_the_application_accepts_the_signal_before_its_tasks_load():
    source = (REPO / "backend/app/worker/celery_app.py").read_text(encoding="utf-8")
    assert source.index("\naccept_stop_signal()\n") < source.index("celery_app = TracingCelery(")


def test_every_worker_waits_for_its_launcher_before_the_signal():
    workers = []
    for name in ("worker-deployments.yaml", "worker-children-deployment.yaml"):
        for document in yaml.safe_load_all((REPO / "k8s/base" / name).read_text(encoding="utf-8")):
            if document and document["kind"] == "Deployment":
                workers += [c for c in document["spec"]["template"]["spec"]["containers"]
                            if "app.worker.worker_process" in c.get("command", [])]
    assert len(workers) == 5
    for container in workers:
        assert container["lifecycle"]["preStop"]["exec"]["command"] == ["sleep", "2"]
