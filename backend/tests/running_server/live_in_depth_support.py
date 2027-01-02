"""Forms of live runs: senders of every kind, and one check of a run in every state."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from api_client import SetupFailed, expect
from live_support import COUNTS, active, run_page, single
from roles_support import mark

KNOWN = ("PASSED", "FAILED", "BROKEN", "SKIPPED")


def each(items, check):
    """Check several things at once: four, so that the server has room for its own work."""
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(check, items))


def conclude(problems, about):
    """Fail with every problem in one message."""
    assert not problems, f"{about}, {len(problems)} in all: " + "; ".join(str(one)[:280] for one in problems[:10])


def noise(kind, **more):
    return {"event_type": kind, **more}


def outcome(event):
    return str(event.get("status") or "").upper()


def counts_of(events):
    """Counts of what was sent, in the order of COUNTS."""
    states = [outcome(event) for event in events]
    return (len(states), *(states.count(name.upper()) for name in COUNTS[1:]))


def ended_as(events):
    """The status a run must end with, or None where the text leaves it open."""
    states = {outcome(event) for event in events}
    if states & {"FAILED", "BROKEN"}:
        return "FAILED"
    if states <= {"SKIPPED"}:
        return "STOPPED"
    return "PASSED" if states <= {"PASSED", "SKIPPED"} else None


def one_page(reader, run, **params):
    return expect(reader.get(f"runs/{run}/tests", **params), 200).json()


def paged(reader, run, size, **params):
    """All rows of the test list in pages of one size, and the total and number of pages it states."""
    first = one_page(reader, run, size=size, page=1, **params)
    rows = list(first["items"])
    for page in range(2, first["pages"] + 1):
        rows += one_page(reader, run, size=size, page=page, **params)["items"]
    return rows, first["total"], first["pages"]


def key_of(row):
    return row["test_name"], row.get("class_name")


def compare_list(rows, total, events, what):
    """What is wrong with a test list that must hold exactly these results. ``events`` name each test once."""
    problems = []
    wanted = {key_of(event): event for event in events}
    held = [key_of(row) for row in rows]
    if total != len(events):
        problems.append(f"{what} states {total} tests instead of {len(events)}")
    if len(rows) != len(events):
        problems.append(f"{what} lists {len(rows)} tests instead of {len(events)}")
    if len(set(held)) != len(held):
        problems.append(f"{what} lists a test twice")
    if set(held) - set(wanted):
        problems.append(f"{what} lists {len(set(held) - set(wanted))} tests that were not sent")
    if set(wanted) - set(held):
        problems.append(f"{what} lacks {len(set(wanted) - set(held))} of the tests sent")
    other = sum(
        outcome(wanted[key_of(row)]) in KNOWN and row["status"] != outcome(wanted[key_of(row)])
        for row in rows
        if key_of(row) in wanted
    )
    if other:
        problems.append(f"{what} gives {other} tests another outcome than was sent")
    return problems


def look_at(reader, project, run, events, what, size=200, planned=None):
    """A run that streams: its status, its totals so far, the number of tests that were announced and, unless
    ``size`` is None, its test list."""
    problems, wanted = [], counts_of(events)
    page = run_page(reader, run)
    if page["status"] != "IN_PROGRESS":
        problems.append(f"{what} reads {page['status']} while it streams")
    elif (totals := tuple(page[name + "_tests"] for name in COUNTS)) != wanted:
        problems.append(f"{what} has the totals {totals} on its page, while it streams, instead of {wanted}")
    elif page["planned_tests"] != planned:
        problems.append(f"{what} plans {page['planned_tests']} tests on its page instead of {planned}")
    row = active(reader, project).get(run)
    if row is None:
        problems.append(f"{what} is missing from the active sessions")
    elif tuple(row[name] for name in COUNTS) != wanted:
        problems.append(f"{what} has the live totals {tuple(row[name] for name in COUNTS)} instead of {wanted}")
    elif row["planned_tests"] != planned:
        problems.append(f"{what} plans {row['planned_tests']} tests in the live list instead of {planned}")
    if size is None:
        return problems
    rows, total, _ = paged(reader, run, size)
    return problems + compare_list(rows, total, events, f"{what}, while it streams, the test list")


def settle(reader, run, what, seconds=60):
    """Wait until the run says that its stored results are complete. Gives its page and what is wrong."""
    deadline = time.monotonic() + seconds
    while not ((page := run_page(reader, run)).get("result_projection") or {}).get("complete"):
        if time.monotonic() > deadline:
            break
        time.sleep(0.4)
    if "result_projection" not in page:
        raise SetupFailed("the run page no longer says whether its results are stored")
    done = (page["result_projection"] or {}).get("complete")
    return page, [] if done else [f"{what} never has its stored results complete"]


def look_back(reader, run, events, what, size=200):
    """A run that has ended: its status, its counts, and its test list."""
    page, problems = settle(reader, run, what)
    wanted, status = counts_of(events), ended_as(events)
    if status and page["status"] != status:
        problems.append(f"{what} ended {page['status']} instead of {status}")
    if page["status"] == "IN_PROGRESS":
        problems.append(f"{what} still reads as in progress")
    got = tuple(page[name + "_tests"] for name in COUNTS)
    if got != wanted:
        problems.append(f"{what} counts {got} instead of {wanted}")
    stored = page["result_projection"].get("total")
    if stored is not None and stored != len(events):
        problems.append(f"{what} says that {stored} results are stored instead of {len(events)}")
    if size is None:
        return problems
    rows, total, _ = paged(reader, run, size)
    return problems + compare_list(rows, total, events, f"{what}, finished, the test list")


def together(*jobs):
    """Run checks at the same time and give everything they found."""
    return sum(each(jobs, lambda job: job()), [])


def look_back_at(reader, wanted, size=200):
    """Several ended runs at once: {what: (run, events)}."""
    return sum(each(wanted.items(), lambda one: look_back(reader, one[1][0], one[1][1], one[0], size)), [])


def by_key(http):
    """A holder of a key in the place of a person."""
    return SimpleNamespace(http=http)


class Keyed:
    """A run streamed with only a project key, in batches or as single events."""

    def __init__(self, http, name=None, **meta):
        self.http, self.name, self.meta = http, name or "keyed-" + mark(), meta
        self.sent, self.run, self.opened = [], None, None

    def ingest(self, events, batch=None, http=None):
        """The raw answer to one batch."""
        body = {"run_id": self.name, "batch_id": batch or mark(), "events": events}
        if self.meta:
            body["meta"] = self.meta
        return (http or self.http).post("stream/ingest", json=body)

    def one(self, kind, http=None, **more):
        """The raw answer to one single event."""
        return single(http or self.http, self.name, {"type": kind, **more})

    def took(self, answer, events):
        body = expect(answer, 202).json()
        self.sent += [event for event in events if event.get("event_type") == "test_result"]
        if self.run is None:
            self.run, self.opened = body["session_id"], body.get("created_session")
        return body

    def send(self, *events, http=None):
        return self.took(self.ingest(list(events), http=http), events)

    def send_singly(self, *events, http=None):
        for event in events:
            fields = {name: value for name, value in event.items() if name != "event_type"}
            self.took(self.one(event["event_type"], http=http, **fields), [event])

    def complete(self):
        return expect(self.ingest([noise("run_complete")]), 202)


class Listener(threading.Thread):
    """One connection to a project's live stream."""

    def __init__(self, http, project):
        super().__init__(daemon=True)
        self.http, self.project, self.seen = http, project, []
        self.stop, self.ready, self.problem = threading.Event(), threading.Event(), None
        self.start()

    def run(self):
        try:
            with self.http.stream("GET", "stream/sse/" + self.project, timeout=20) as answer:
                self.problem = None if answer.status_code == 200 else f"HTTP {answer.status_code}"
                for line in answer.iter_lines():
                    if line.startswith("data:"):
                        self.seen.append(json.loads(line[5:]))
                        self.ready.set()
                    if self.stop.is_set():
                        return
        except Exception as problem:  # reported by the test, not by the thread
            self.problem = self.problem or type(problem).__name__

    def opened(self):
        if not self.ready.wait(30):
            raise SetupFailed(f"the live stream did not open: {self.problem}")
        return self

    def first(self):
        """The runs in the first message, by ID."""
        return {row["run_id"]: row for row in self.seen[0].get("sessions", [])}
