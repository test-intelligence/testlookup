"""The worker barrier acts only on an acknowledged request and always restores the worker."""

import json
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

import pytest

from worker_barrier import BarrierServer, FrozenWorker, WorkerBarrier, services_holding


class Worker:
    def __init__(self):
        self.events = []
        self.fail_stop = False

    def stop(self):
        if self.fail_stop:
            raise ConnectionError("private engine output")
        self.events.append("stop")

    def start(self):
        self.events.append("start")


@pytest.fixture
def worker():
    return Worker()


def test_hold_and_release_are_acknowledged_in_order(tmp_path, worker):
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        assert barrier.hold() == {"action": "hold", "ok": True, "held": True}
        assert worker.events == ["stop"]
        # A second hold is acknowledged without stopping the worker again.
        barrier.hold()
        assert worker.events == ["stop"]
        assert barrier.release() == {"action": "release", "ok": True, "held": False}
        assert worker.events == ["stop", "start"]
        barrier.release()
    assert worker.events == ["stop", "start"]
    assert not list(tmp_path.glob("*.request"))


def test_exit_while_held_restores_the_worker(tmp_path, worker):
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, interval=0.01):
        WorkerBarrier(tmp_path, timeout=5, interval=0.01).hold()
    assert worker.events == ["stop", "start"]


def test_failed_stop_is_reported_without_engine_output(tmp_path, worker):
    worker.fail_stop = True
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, interval=0.01):
        with pytest.raises(RuntimeError, match="ConnectionError") as failure:
            WorkerBarrier(tmp_path, timeout=5, interval=0.01).hold()
    assert "private" not in str(failure.value)
    assert worker.events == []
    (acknowledgement,) = tmp_path.glob("*.ack")
    assert "private" not in acknowledgement.read_text(encoding="utf-8")


def test_unacknowledged_request_times_out_instead_of_assuming_a_hold(tmp_path):
    barrier = WorkerBarrier(tmp_path, timeout=0.05, interval=0.01)
    with pytest.raises(TimeoutError):
        barrier.hold()


def test_foreign_files_are_ignored(tmp_path, worker):
    (tmp_path / "hold-not-a-token.request").write_text("{}", encoding="utf-8")
    (tmp_path / "delete-0123456789abcdef0123456789abcdef.request").write_text("{}", encoding="utf-8")
    server = BarrierServer(tmp_path, stop=worker.stop, start=worker.start)
    server.handle_pending()
    assert worker.events == [] and not list(tmp_path.glob("*.ack"))


def test_environment_selects_the_shared_directory(tmp_path):
    assert WorkerBarrier.from_environment({}) is None
    assert WorkerBarrier.from_environment({"TL_CONTROL_DIR": str(tmp_path / "absent")}) is None
    barrier = WorkerBarrier.from_environment({"TL_CONTROL_DIR": str(tmp_path)})
    assert barrier.directory == tmp_path


def test_acknowledgement_is_written_atomically(tmp_path, worker):
    seen = []
    release = threading.Event()

    def stop():
        seen.extend(path.name for path in tmp_path.glob("*.ack"))
        release.set()

    with BarrierServer(tmp_path, stop=stop, start=worker.start, interval=0.01):
        answer = WorkerBarrier(tmp_path, timeout=5, interval=0.01).hold()
    assert release.is_set() and seen == []
    assert answer["held"] is True
    for path in tmp_path.glob("*.ack"):
        assert json.loads(path.read_text(encoding="utf-8"))["ok"] is True


class Engine:
    """Records what the frozen-worker hold asks of Compose and of the engine."""

    def __init__(self, listed="0f3c\n"):
        self.listed = listed
        self.calls = []
        self.fail_unpause = False

    def compose(self, *arguments, **options):
        self.calls.append(("compose", arguments))
        return SimpleNamespace(stdout=self.listed if arguments[0] == "ps" else "")

    def run(self, argv, *, check):
        self.calls.append(("engine", tuple(argv)))
        if argv[1] == "unpause" and self.fail_unpause and check:
            raise subprocess.CalledProcessError(125, argv)
        return SimpleNamespace(returncode=0)

    def frozen(self):
        return FrozenWorker("podman", self.compose, 300, run=self.run)


CONFIRM = ("up", "-d", "--no-deps", "--no-recreate", "--wait", "--wait-timeout", "300", "worker")


def test_hold_freezes_the_listed_worker_through_the_engine():
    engine = Engine()
    frozen = engine.frozen()
    frozen.hold()
    assert engine.calls == [
        ("compose", ("ps", "--quiet", "worker")),
        ("engine", ("podman", "pause", "0f3c")),
    ]
    assert frozen.container == "0f3c"


def test_release_thaws_through_the_engine_before_compose_confirms():
    engine = Engine()
    frozen = engine.frozen()
    frozen.hold()
    del engine.calls[:]
    frozen.release()
    # Compose refuses to start a frozen container, so the thaw comes first.
    assert engine.calls == [("engine", ("podman", "unpause", "0f3c")), ("compose", CONFIRM)]
    assert frozen.container is None


def test_worker_is_never_stopped_or_thawed_through_compose():
    engine = Engine()
    frozen = engine.frozen()
    frozen.hold()
    frozen.release()
    verbs = {arguments[0] for kind, arguments in engine.calls if kind == "compose"}
    # A stop takes the container off the networks; Compose cannot thaw on Podman.
    assert verbs == {"ps", "up"}


@pytest.mark.parametrize("listed", ["", "0f3c\n9a1b\n"])
def test_hold_refuses_unless_exactly_one_worker_is_running(listed):
    engine = Engine(listed)
    frozen = engine.frozen()
    with pytest.raises(RuntimeError, match="exactly one"):
        frozen.hold()
    assert [kind for kind, _ in engine.calls] == ["compose"]
    assert frozen.container is None


def test_failed_thaw_stays_known_for_the_final_cleanup():
    engine = Engine()
    frozen = engine.frozen()
    frozen.hold()
    engine.fail_unpause = True
    with pytest.raises(subprocess.CalledProcessError):
        frozen.release()
    assert frozen.container == "0f3c"
    assert ("compose", CONFIRM) not in engine.calls
    # The cleanup before ``down`` tries once more and never raises.
    frozen.thaw(check=False)
    assert frozen.container is None
    # Nothing is left to thaw, so a further cleanup asks the engine nothing.
    frozen.thaw(check=False)
    thaws = [call for call in engine.calls if call == ("engine", ("podman", "unpause", "0f3c"))]
    assert len(thaws) == 2


def test_barrier_holds_and_restores_a_frozen_worker(tmp_path):
    engine = Engine()
    frozen = engine.frozen()
    with BarrierServer(tmp_path, stop=frozen.hold, start=frozen.release, interval=0.01):
        WorkerBarrier(tmp_path, timeout=5, interval=0.01).hold()
        assert frozen.container == "0f3c"
    # The runner left during the hold: the worker is thawed and confirmed.
    assert engine.calls[-2:] == [("engine", ("podman", "unpause", "0f3c")), ("compose", CONFIRM)]
    assert frozen.container is None


def test_orchestrator_freezes_the_worker_and_thaws_before_removal():
    source = (Path(__file__).parent / "ephemeral.py").read_text(encoding="utf-8")
    assert "BarrierServer(control, stop=frozen.hold, start=frozen.release, scan=scan_logs)" in source
    # The scan reads the three application services' logs and passes on names only.
    assert '"logs", "--no-color", "backend", "worker", "worker-children",' in source
    assert "def scan_logs(needles, kind):" in source
    assert "return services_holding(result.stdout.splitlines(), needles, kind)" in source
    assert '"stop"' not in source
    assert source.index("frozen.thaw(check=False)") < source.index('invoke("down"')


LOGS = [
    "backend-1  | request_id=11111111-2222-3333-4444-555555555555 status=503 reason=model_unavailable",
    "worker-1   | task received 11111111-2222-3333-4444-555555555555",
    "worker-1   | pasted-text-canary-0001 was written here",
    "a line with no service prefix and pasted-text-canary-0001",
    "backend-1  | plain | body | with separators and evidence-canary-0002",
    # The development profile's statement echo, as the driver's own handler and as the product's writes it.
    "backend-1  | 2026-01-01 00:00:00,000 INFO sqlalchemy.engine.Engine [generated in 0.00012s] "
    "('REQ-71: Orders show stored-text-canary-0003.',)",
    'worker-1   | {"event": "[cached since 2.1s ago] (\'stored-text-canary-0003\',)", '
    '"logger": "sqlalchemy.engine.Engine", "level": "info"}',
    'worker-children-1 | {"event": "generation saved", "logger": "app.tasks", "note": "both-kinds-canary-0004"}',
    "worker-children-1 | 2026-01-01 00:00:00,000 INFO sqlalchemy.engine.Engine [raw sql] ('both-kinds-canary-0004',)",
    # An application line that quotes a database error is not the statement echo.
    'backend-1  | {"event": "sync failed", "error": "sqlalchemy.exc.DBAPIError: error-text-canary-0005"}',
]


def test_services_holding_names_services_and_never_returns_a_line():
    found = services_holding(
        LOGS, ("11111111-2222-3333-4444-555555555555", "pasted-text-canary-0001", "evidence-canary-0002", "absent-token"),
    )
    assert found == {
        "11111111-2222-3333-4444-555555555555": ["backend-1", "worker-1"],
        "pasted-text-canary-0001": ["worker-1"],
        "evidence-canary-0002": ["backend-1"],
        "absent-token": [],
    }
    # A token is plain text, not a pattern, and a service name is not searched.
    assert services_holding(LOGS, ("status=5.3", "backend-1")) == {"status=5.3": [], "backend-1": []}


def test_services_holding_tells_the_statement_echo_from_every_other_line():
    tokens = (
        "stored-text-canary-0003", "both-kinds-canary-0004", "error-text-canary-0005", "pasted-text-canary-0001",
    )
    assert services_holding(LOGS, tokens) == {
        "stored-text-canary-0003": ["backend-1", "worker-1"], "both-kinds-canary-0004": ["worker-children-1"],
        "error-text-canary-0005": ["backend-1"], "pasted-text-canary-0001": ["worker-1"],
    }
    assert services_holding(LOGS, tokens, "all") == services_holding(LOGS, tokens)
    # Only the echo: the stored text is there in both forms, the two application lines are not read.
    assert services_holding(LOGS, tokens, "statement_echo") == {
        "stored-text-canary-0003": ["backend-1", "worker-1"], "both-kinds-canary-0004": ["worker-children-1"],
        "error-text-canary-0005": [], "pasted-text-canary-0001": [],
    }
    # Every other line: a token an application line also wrote is still found.
    assert services_holding(LOGS, tokens, "other") == {
        "stored-text-canary-0003": [], "both-kinds-canary-0004": ["worker-children-1"],
        "error-text-canary-0005": ["backend-1"], "pasted-text-canary-0001": ["worker-1"],
    }
    with pytest.raises(ValueError, match="statement echo"):
        services_holding(LOGS, tokens, "some")


def test_scan_is_answered_with_service_names_only(tmp_path, worker):
    asked = []

    def scan(needles, kind):
        asked.append((needles, kind))
        return services_holding(LOGS, needles, kind)

    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, scan=scan, interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        found = barrier.services_logging(["pasted-text-canary-0001", "absent-token"])
    assert found == {"pasted-text-canary-0001": ["worker-1"], "absent-token": []}
    assert asked == [(("pasted-text-canary-0001", "absent-token"), "all")]
    # A scan neither holds nor releases the worker.
    assert worker.events == []
    (acknowledgement,) = tmp_path.glob("*.ack")
    answer = json.loads(acknowledgement.read_text(encoding="utf-8"))
    assert answer == {"action": "scan", "ok": True, "held": False, "found": found}
    assert "was written here" not in acknowledgement.read_text(encoding="utf-8")


def test_scan_reads_the_kind_of_line_asked_for(tmp_path, worker):
    asked = []

    def scan(needles, kind):
        asked.append(kind)
        return services_holding(LOGS, needles, kind)

    token = "stored-text-canary-0003"
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, scan=scan, interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        assert barrier.services_logging([token], lines="other") == {token: []}
        assert barrier.services_logging([token], lines="statement_echo") == {token: ["backend-1", "worker-1"]}
        assert barrier.services_logging([token]) == {token: ["backend-1", "worker-1"]}
        # A kind the scan does not know is refused before any log is read.
        with pytest.raises(RuntimeError, match="ValueError"):
            barrier.services_logging([token], lines="some")
    assert asked == ["other", "statement_echo", "all"]


LATE = "11111111-2222-3333-4444-555555555555"
NOT_YET = [line for line in LOGS if LATE not in line]


class Clock:
    """The barrier module's clock for one test: time passes only in a pause."""

    def __init__(self):
        self.now, self.pauses = 100.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds


def test_scan_is_repeated_until_the_lines_read_hold_the_marker(tmp_path, worker):
    asked = []

    def scan(needles, kind):
        asked.append((needles, kind))
        return services_holding(LOGS if len(asked) >= 3 else NOT_YET, needles, kind)

    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, scan=scan, interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        found = barrier.services_logging_after(LATE, ["stored-text-canary-0003"], lines="other", seconds=10, pause=0.01)
    # The answer is the scan that showed the marker, and it is for the lines asked for.
    assert found == {LATE: ["backend-1", "worker-1"], "stored-text-canary-0003": []}
    assert asked == [((LATE, "stored-text-canary-0003"), "other")] * 3
    assert worker.events == []


def test_scan_that_holds_the_marker_at_once_is_made_once(monkeypatch, tmp_path):
    barrier, clock, asked = WorkerBarrier(tmp_path), Clock(), []

    def scanned(needles, lines="all"):
        asked.append((needles, lines))
        return services_holding(LOGS, needles, lines)

    monkeypatch.setattr("worker_barrier.time", clock)
    monkeypatch.setattr(barrier, "services_logging", scanned)
    found = barrier.services_logging_after(LATE, ["absent-token"])
    assert found == {LATE: ["backend-1", "worker-1"], "absent-token": []}
    assert (asked, clock.pauses) == ([([LATE, "absent-token"], "all")], [])


def test_scan_gives_up_on_a_marker_no_line_holds(monkeypatch, tmp_path):
    barrier, clock, asked = WorkerBarrier(tmp_path), Clock(), []

    def scanned(needles, lines="all"):
        asked.append(lines)
        assert len(asked) <= 50, "The scan went on past its time"
        return services_holding(NOT_YET, needles, lines)

    monkeypatch.setattr("worker_barrier.time", clock)
    monkeypatch.setattr(barrier, "services_logging", scanned)
    found = barrier.services_logging_after(LATE, ["pasted-text-canary-0001"], lines="other", seconds=10, pause=4)
    # The last answer comes back with the marker unseen, for the caller to assert on.
    assert found == {LATE: [], "pasted-text-canary-0001": ["worker-1"]}
    # Scans at 0, 4 and 8 seconds, and the one at 12 that finds the time is up.
    assert (asked, clock.pauses) == (["other"] * 4, [4, 4, 4])


def test_scan_keeps_a_held_worker_held(tmp_path, worker):
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start,
                       scan=lambda needles, kind: services_holding(LOGS, needles, kind), interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        barrier.hold()
        assert barrier.services_logging(["evidence-canary-0002"]) == {"evidence-canary-0002": ["backend-1"]}
        assert worker.events == ["stop"]
        barrier.release()
    assert worker.events == ["stop", "start"]


@pytest.mark.parametrize(
    "needles",
    [
        [], ["short"], ["has space in it"], ["pattern.*here"], ["a" * 121], [12345678], "pasted-text-canary-0001",
        ["token-number-%04d" % number for number in range(17)], ["-starts-with-a-dash"], [""], None,
    ],
)
def test_scan_refuses_anything_but_a_few_plain_tokens(tmp_path, worker, needles):
    read = []
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start,
                       scan=lambda asked, kind: read.append(asked) or {}, interval=0.01):
        with pytest.raises(RuntimeError, match="ValueError|TypeError|AttributeError"):
            WorkerBarrier(tmp_path, timeout=5, interval=0.01)._call("scan", needles=needles)
    assert read == []


def test_scan_without_a_log_reader_is_refused(tmp_path, worker):
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, interval=0.01):
        with pytest.raises(RuntimeError, match="NotImplementedError"):
            WorkerBarrier(tmp_path, timeout=5, interval=0.01).services_logging(["pasted-text-canary-0001"])
    assert worker.events == []


def test_failed_scan_is_reported_without_log_output(tmp_path, worker):
    def scan(_needles, _kind):
        raise ConnectionError("private log line with pasted-text-canary-0001")

    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start, scan=scan, interval=0.01):
        with pytest.raises(RuntimeError, match="ConnectionError") as failure:
            WorkerBarrier(tmp_path, timeout=5, interval=0.01).services_logging(["pasted-text-canary-0001"])
    assert "private" not in str(failure.value)
    (acknowledgement,) = tmp_path.glob("*.ack")
    assert "private" not in acknowledgement.read_text(encoding="utf-8")


def test_scan_answer_must_cover_every_token(tmp_path, worker, monkeypatch):
    with BarrierServer(tmp_path, stop=worker.stop, start=worker.start,
                       scan=lambda needles, kind: {needles[0]: ["backend-1", 7]}, interval=0.01):
        barrier = WorkerBarrier(tmp_path, timeout=5, interval=0.01)
        # A reader that answers for fewer tokens is completed with "no service".
        assert barrier.services_logging(["pasted-text-canary-0001", "absent-token"]) == {
            "pasted-text-canary-0001": ["7", "backend-1"], "absent-token": [],
        }
        monkeypatch.setattr(barrier, "_call", lambda action, **payload: {"found": {"other": []}})
        with pytest.raises(RuntimeError, match="every token"):
            barrier.services_logging(["pasted-text-canary-0001"])
