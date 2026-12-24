"""Hold and release the disposable stack's ingestion worker by explicit handshake.

A release test runs on the stack's private network and cannot reach the
container engine. To observe a genuinely pending upload receipt it writes a
request file into a control directory shared with the orchestrator. The
orchestrator freezes or thaws only this run's ``worker`` container and answers
with an acknowledgement file. The test proceeds on the acknowledgement, never
on elapsed time, and the orchestrator restores the worker when it exits.

The same handshake answers one question about the stack's service logs: which
services logged a given token. The answer names services only. No log line
leaves the orchestrator.

The disposable stack runs the product's development profile, in which the
database driver echoes every statement and its values into the service log. A
scan can read every line, only that echo, or every line but that echo.

A line reaches the engine's log a moment after its service wrote it. A test
that has just made a request names a token from that request's own log line,
and the scan is repeated until the lines read hold it.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

ENVIRONMENT = "TL_CONTROL_DIR"
ACTIONS = ("hold", "release", "scan")
REQUEST = re.compile(r"(hold|release|scan)-([0-9a-f]{32})\.request")
#: A token a release test may ask about: plain text, never a pattern.
NEEDLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{7,119}")
MAX_NEEDLES = 16
#: On every line the database driver's statement echo writes. The product
#: switches that echo on in its development profile only.
STATEMENT_ECHO = "sqlalchemy.engine"
#: The lines a scan may read.
LINES = ("all", "statement_echo", "other")


def _write(path, payload):
    pending = path.with_name(path.name + ".tmp")
    pending.write_text(json.dumps(payload), encoding="utf-8")
    pending.replace(path)


def services_holding(lines, needles, kind="all"):
    """Which services logged each needle, from Compose's ``service | line`` output.

    ``kind`` chooses the lines read: ``all``, ``statement_echo`` (only the
    database driver's echo of a statement or of its values) or ``other``
    (every line but that echo).

    Returns names only: ``{needle: [service, ...]}``, an empty list for a
    needle no service logged.
    """
    if kind not in LINES:
        raise ValueError("A scan reads all lines, the statement echo or the other lines")
    found = {needle: set() for needle in needles}
    for line in lines:
        service, separator, body = line.partition(" | ")
        if not separator:
            continue
        if kind != "all" and (STATEMENT_ECHO in body) != (kind == "statement_echo"):
            continue
        for needle in needles:
            if needle in body:
                found[needle].add(service.strip())
    return {needle: sorted(names) for needle, names in found.items()}


class FrozenWorker:
    """Orchestrator side. Hold the run's worker by freezing its processes.

    The worker is frozen, not stopped. A stopped container leaves the stack's
    private networks, and on Podman that makes the name service refresh its
    listeners; one of them can then stay silent for many seconds. While it
    does, the API cannot reach the broker inside its publish limit and answers
    503 to every upload. A frozen container keeps its place on the networks.

    The engine is asked directly. Compose can freeze a service on Podman but
    cannot thaw it: it looks a service up among the running containers, and
    Podman does not list a frozen one.
    """

    def __init__(self, engine, compose, wait_timeout, *, run=subprocess.run):
        self._engine = engine
        self._compose = compose
        self._wait_timeout = wait_timeout
        self._run = run
        self.container = None

    def hold(self):
        listed = self._compose(
            "ps", "--quiet", "worker", capture_output=True, text=True
        ).stdout.split()
        if len(listed) != 1:
            raise RuntimeError("Expected exactly one running worker container")
        self._run([self._engine, "pause", listed[0]], check=True)
        self.container = listed[0]

    def thaw(self, *, check=True):
        """Thaw the container this object froze. A frozen one cannot be removed."""
        if self.container is None:
            return
        self._run([self._engine, "unpause", self.container], check=check)
        self.container = None

    def release(self):
        """Thaw the worker, then have Compose confirm it is running and healthy."""
        self.thaw()
        self._compose(
            "up", "-d", "--no-deps", "--no-recreate", "--wait",
            "--wait-timeout", str(self._wait_timeout), "worker",
        )


class BarrierServer:
    """Orchestrator side. ``stop`` and ``start`` act on the owned worker only.

    ``scan(needles, kind)`` reads the owned stack's service logs and returns
    ``services_holding`` for them. Without it a scan request is refused.
    """

    def __init__(self, directory, *, stop, start, scan=None, interval=0.1):
        self.directory = Path(directory)
        self._stop_worker = stop
        self._start_worker = start
        self._scan = scan
        self._interval = interval
        self._finished = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self.held = False

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        # The runner container may write as a different user.
        self.directory.chmod(0o777)
        self._thread.start()
        return self

    def __exit__(self, *_exception):
        self._finished.set()
        self._thread.join()
        if self.held:
            # A runner that exited mid-hold must not leave the stack degraded.
            self._start_worker()
            self.held = False

    def _serve(self):
        while not self._finished.is_set():
            self.handle_pending()
            self._finished.wait(self._interval)

    def handle_pending(self):
        for request in sorted(self.directory.glob("*.request")):
            match = REQUEST.fullmatch(request.name)
            if match is None:
                continue
            action = match.group(1)
            answer = {"action": action, "ok": True}
            try:
                if action == "hold" and not self.held:
                    self._stop_worker()
                    self.held = True
                elif action == "release" and self.held:
                    self._start_worker()
                    self.held = False
                elif action == "scan":
                    answer["found"] = self._services_holding(request)
            except Exception as error:  # noqa: BLE001 - report the type, never engine output
                answer = {"action": action, "ok": False, "error": type(error).__name__}
            answer["held"] = self.held
            _write(request.with_suffix(".ack"), answer)
            request.unlink()


    def _services_holding(self, request):
        if self._scan is None:
            raise NotImplementedError("This orchestrator reads no service logs")
        asked = json.loads(request.read_text(encoding="utf-8"))
        needles, kind = asked.get("needles"), asked.get("lines", "all")
        if (
            not isinstance(needles, list)
            or not 1 <= len(needles) <= MAX_NEEDLES
            or not all(isinstance(needle, str) and NEEDLE.fullmatch(needle) for needle in needles)
        ):
            raise ValueError("A scan names 1 to 16 plain tokens")
        if kind not in LINES:
            raise ValueError("A scan reads all lines, the statement echo or the other lines")
        found = self._scan(tuple(needles), kind)
        # Service names only, whatever the reader returned.
        return {needle: sorted(str(name) for name in found.get(needle, ())) for needle in needles}


class WorkerBarrier:
    """Test side. Every call returns only after the orchestrator acknowledged it."""

    def __init__(self, directory, *, timeout=180, interval=0.1):
        self.directory = Path(directory)
        self.timeout = timeout
        self.interval = interval

    @classmethod
    def from_environment(cls, environment=os.environ):
        directory = environment.get(ENVIRONMENT)
        if not directory or not Path(directory).is_dir():
            return None
        return cls(directory)

    def _call(self, action, **payload):
        if action not in ACTIONS:
            raise ValueError("Unknown barrier action")
        name = f"{action}-{uuid.uuid4().hex}"
        _write(self.directory / (name + ".request"), {"action": action, **payload})
        acknowledgement = self.directory / (name + ".ack")
        deadline = time.monotonic() + self.timeout
        while not acknowledgement.is_file():
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Worker {action} was not acknowledged")
            time.sleep(self.interval)
        answer = json.loads(acknowledgement.read_text(encoding="utf-8"))
        if not answer.get("ok"):
            raise RuntimeError(f"Worker {action} failed: {answer.get('error')}")
        return answer

    def hold(self):
        answer = self._call("hold")
        if answer["held"] is not True:
            raise RuntimeError("Worker hold was not applied")
        return answer

    def release(self):
        answer = self._call("release")
        if answer["held"] is not False:
            raise RuntimeError("Worker release was not applied")
        return answer

    def services_logging(self, needles, lines="all"):
        """Which of the stack's services logged each token: ``{token: [service, ...]}``.

        ``lines`` is ``all``, ``statement_echo`` or ``other``, as in ``services_holding``.
        """
        needles = list(needles)
        found = self._call("scan", needles=needles, lines=lines).get("found")
        if not isinstance(found, dict) or set(found) != set(needles):
            raise RuntimeError("Log scan was not answered for every token")
        return found

    def services_logging_after(self, marker, needles, lines="all", *, seconds=60, pause=1):
        """A scan of the lines asked for that has read as far as ``marker``.

        A line reaches the engine's log a moment after its service wrote it, so
        a scan made straight after a request can miss that request's lines.
        ``marker`` is a token a service wrote after everything the caller asks
        about. The scan is repeated until it shows ``marker`` or ``seconds``
        have passed. The last answer is returned either way, ``marker`` among
        its tokens, and the caller asserts on it.
        """
        needles = [marker, *needles]
        deadline = time.monotonic() + seconds
        while True:
            found = self.services_logging(needles, lines)
            if found[marker] or time.monotonic() >= deadline:
                return found
            time.sleep(pause)
