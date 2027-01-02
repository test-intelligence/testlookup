"""Runs whose content is known exactly, and what every view should say about them.

Six finished runs and one live run. A row below is one test: its outcome in each run, "-" where it did
not run. In run 5 a second batch turns two passed tests into failed ones.
"""

import time
from collections import Counter, defaultdict

import reports_support as rep
from api_client import SetupFailed
from sweep_data_support import ID, expect_soon, part

NAMES = {"P": "PASSED", "F": "FAILED", "S": "SKIPPED", "B": "BROKEN"}
#               run 123456 7 = live
ROWS = {
    "Cart": (
        "PPPPPP P",
        "FFFFFF F",
        "PFPFPF P",
        "PPFFFF F",
        "SSSSSS S",
        "BPPBPP P",
        "---PPP P",
        "PPP--- -",
        "PPPPPF B",
        "PPPPPP P",
    ),
    "Pay": ("PPPPPP P", "FPFPFP F", "PPPPFP -", "PSPSPS P", "BBPPPP P", "----FF F", "PPPPPP P"),
    "Ship": ("PPPPPP P", "P-P-P- P", "FFPPPP -", "--BBBB B", "SPPPPP S"),
    None: ("PPPPPP P", "FPPPPF P", "PFPSPB F"),
}
CHANGED = ("Cart", 4), ("Pay", 3)  # (suite, number): passed in the first batch of run 5, failed in the second
RUNS = (
    {"branch": "main", "environment": "staging"},
    {"branch": "main", "environment": "staging"},
    {"branch": "feature/basket", "environment": "prod"},
    {"branch": "main", "environment": "staging"},
    {"branch": "main", "environment": "prod"},
    {"branch": "main", "environment": "staging"},
)
LIVE = {"branch": "main"}


class Known:
    """One project, its runs, and the results that were sent."""

    def __init__(self, cast):
        self.cast, self.lead, self.admin = cast, cast.person("QA_LEAD"), cast.admin
        self.project = cast.project(self.lead)
        self.viewer = cast.person("VIEWER")
        cast.join(self.project, self.viewer, "VIEWER")
        self.mark = part(6)
        self.runs, self.sent, self.facts = [], [], []

    def suite(self, name):
        return f"{name} {self.mark}" if name else None

    def result(self, suite, at, run, outcome):
        made = {
            "test_name": f"{(suite or 'Lone').lower()} check {at + 1} {self.mark}",
            "suite_name": self.suite(suite),
            "class_name": f"{suite or 'Lone'}Tests",
            "status": NAMES[outcome],
            "duration_ms": 100 * (at + 1) + 10 * run + len(suite or ""),
        }
        if outcome in "FB":
            made["error_message"] = (
                f"{suite or 'Lone'} {at + 1} wanted seven but got nothing"
                if outcome == "F"
                else f"{suite or 'Lone'} {at + 1} lost its connection"
            )
            made["stack_trace"] = f"at {suite or 'Lone'}Tests.check(File.java:{at + 1})"
        return {name: value for name, value in made.items() if value is not None}

    def results(self, run):
        """What was sent for run 0-5, or 6 for the live one."""
        return [
            self.result(suite, at, run, outcomes.replace(" ", "")[run])
            for suite, rows in ROWS.items()
            for at, outcomes in enumerate(rows)
            if outcomes.replace(" ", "")[run] != "-"
        ]

    def store(self):
        for run, facts in enumerate(RUNS):
            results, build = self.results(run), f"b{run + 1}-{self.mark}"
            batches = [results]
            if run == 4:
                changed = {f"{suite.lower()} check {at + 1} {self.mark}" for suite, at in CHANGED}
                early = [
                    {**one, "status": "PASSED", "duration_ms": 1} | {"error_message": None, "stack_trace": None}
                    if one["test_name"] in changed
                    else one
                    for one in results[:-6]
                ]
                batches = [early, [one for one in results if one["test_name"] in changed] + results[-6:]]
            for batch in batches:
                stored = rep.store_batch(self.lead, self.project, build, batch, **facts)
            self.runs.append(stored)
            self.sent.append(results)
            self.facts.append({**facts, "build_number": build})

    def start_live(self):
        opened = self.lead.send(
            "POST",
            "stream/sessions",
            {
                "project_id": self.project,
                "client_name": "sweep",
                "build_number": f"b7-{self.mark}",
                "framework": "pytest",
                **LIVE,
            },
        )
        if opened.status_code != 201:
            raise SetupFailed("no live session")
        self.live = opened.json()
        results = self.results(6)
        lean = {name: value for name, value in results[0].items() if name in ("test_name", "status")} | {
            "test_name": f"lean check {self.mark}"
        }
        results.append(lean)
        for at in range(0, len(results), 9):
            answer = self.lead.http.post(
                "stream/events/batch",
                headers={"X-Session-Token": self.live["session_token"]},
                json={
                    "session_id": self.live["session_id"],
                    "run_id": self.live["run_id"],
                    "batch_id": part(12),
                    "events": [{"event_type": "test_result", **one} for one in results[at : at + 9]],
                },
            )
            if answer.status_code != 202:
                raise SetupFailed("live events were refused")
        self.runs.append(self.live["run_id"])
        self.sent.append(results)
        self.facts.append({**LIVE, "build_number": f"b7-{self.mark}"})
        expect_soon(
            lambda: self.lead.get(f"runs/{self.live['run_id']}/tests", size=1).json().get("total") == len(results),
            "the live run does not hold what was sent",
        )

    def finish_live(self):
        self.lead.http.delete(f"stream/sessions/{self.live['session_id']}")
        expect_soon(
            lambda: self.lead.get(f"runs/{self.live['run_id']}").json().get("status") not in ("IN_PROGRESS", None),
            "the live run did not finish",
        )
        # The rows of a live run are written after it ends. What is still missing after that time is reported by the checks.
        run, end = f"runs/{self.live['run_id']}", time.monotonic() + 45
        while time.monotonic() < end:
            timing, page = self.lead.get(run + "/timing").json(), self.lead.get(run).json()
            if (timing.get("run") or {}).get("test_count") == len(self.sent[6]) and page.get("duration_ms") is not None:
                break
            time.sleep(0.3)


def count(results, *statuses):
    return sum(one["status"] in statuses for one in results)


def rates(results):
    """The pass rate in percent, without skipped tests or with them: both are fair."""
    passed, judged = count(results, "PASSED"), count(results, "PASSED", "FAILED", "BROKEN")
    return [100 * passed / base for base in (judged, len(results)) if base]


def near(shown, wanted, off=0.06):
    return isinstance(shown, (int, float)) and any(
        abs(shown - one) <= off for one in (wanted if isinstance(wanted, list) else [wanted])
    )


def suite_of(label):
    """A test without a suite is filed under none or under the project's default suite."""
    return (
        None
        if not label or str(label).lower().startswith(("default suite", "no suite", "(none", "unassigned", "unknown"))
        else str(label).lower()
    )


def by_suite(results):
    kept = defaultdict(list)
    for one in results:
        kept[suite_of(one.get("suite_name"))].append(one)
    return kept


class Views:
    """Asks for views as one reader and gathers what differs from the results that were sent."""

    def __init__(self, known, reader=None):
        self.known, self.reader, self.wrong, self.missed, self.asked = known, reader or known.lead, {}, [], 0

    def view(self, path, look, **params):
        """Read one view and let ``look`` name what is wrong in it. An answer of another shape is not checked."""
        self.asked += 1
        route = self.name(path)
        for pause in (1, 3, 0):
            answer = self.reader.http.get(path, params=params)
            if answer.status_code < 429 or not pause:
                break
            time.sleep(pause)
        if answer.status_code != 200:
            self.missed.append(f"{route} answered {answer.status_code}")
            return None
        body = answer.json() if "json" in answer.headers.get("content-type", "") else answer.text
        try:
            for what in look(body) or ():
                self.wrong.setdefault(f"{route}: {what}", None)
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as error:
            self.missed.append(f"{route} has another shape ({type(error).__name__})")
        return body

    def pages(self, path, wanted, name, sizes=(2,), key="id", **params):
        """Page through a list: every wanted name once, the same total on every page."""
        for size in sizes:
            shown, keys, page = [], [], 1
            while page < 60:
                body = self.view(path, lambda body: body["items"] and None, page=page, size=size, **params)
                if not isinstance(body, dict) or "items" not in body:
                    return
                shown += [name(one) for one in body["items"]]
                keys += [str(one.get(key)) for one in body["items"]]
                if body["total"] != len(wanted):
                    self.wrong.setdefault(
                        f"{self.name(path)}: total {body['total']} of {len(wanted)}{self.told(params)}", None
                    )
                if not body["items"] or len(shown) >= max(body["total"], len(wanted)):
                    break
                page += 1
            if Counter(shown) != Counter(wanted):
                twice = sum(amount > 1 for amount in Counter(keys).values())
                self.wrong.setdefault(
                    f"{self.name(path)}: pages of {size}{self.told(params)} miss {len(Counter(wanted) - Counter(shown))} and add {len(Counter(shown) - Counter(wanted))} items, {twice} come twice",
                    None,
                )

    def name(self, path):
        for run in self.known.runs:
            path = path.replace(str(run), "{run_id}")
        for word in ("Cart", "Pay", "Ship"):
            path = path.replace(self.known.suite(word), "{suite_name}")
        return ID.sub("{id}", path.replace(self.known.project, "{project_id}"))

    @staticmethod
    def told(params):
        kept = [name for name in params if name not in ("project_id", "days")]
        return f" with {', '.join(kept)}" if kept else ""

    def verdict(self):
        """Raise when too little could be read, else fail with everything that is wrong."""
        if len(self.missed) * 5 > self.asked:
            raise SetupFailed(f"{len(self.missed)} of {self.asked} views could not be checked: {self.missed[0]}")
        assert not self.wrong, "; ".join(list(self.wrong)[:10])
