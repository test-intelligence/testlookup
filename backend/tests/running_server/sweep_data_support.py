"""A reader for every route of the API.

It takes the routes from the API reference, fills in real IDs and reads each one. What it cannot fill in is not checked.
"""

import base64
import io
import json
import re
import secrets
import string
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from api_client import SERVER, SetupFailed
from api_routes import ROUTES
from sweep_data_routes_support import NAMING_TODAY, READ_TODAY

ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LETTERS = string.ascii_letters + string.digits
TODAY = time.strftime("%Y-%m-%d", time.gmtime())
THREADS = 6


# Credentials -------------------------------------------------------------------------------------------------------


def part(amount, alphabet=LETTERS):
    """Random text without special characters that holds a digit, a capital and a small letter."""
    while True:
        text = "".join(secrets.choice(alphabet) for _ in range(amount))
        if alphabet is not LETTERS or all(re.search(kind, text) for kind in ("[a-z]", "[A-Z]", "[0-9]")):
            return text


# Reading -----------------------------------------------------------------------------------------------------------


def pdf_text(raw):
    """The drawing operators of a PDF, its text included, when the streams are packed the usual ways."""
    out = []
    for body in re.findall(rb"stream\r?\n(.*?)\r?\n?endstream", raw, re.S):
        for unpack in (zlib.decompress, lambda b: zlib.decompress(base64.a85decode(b.strip().removesuffix(b"~>")))):
            try:
                body = unpack(body)
                break
            except ValueError, zlib.error:
                continue
        out.append(body.decode("latin-1"))
    return "\n".join(out)


def readable(raw, depth=0):
    """All text of an answer: archives and office files are opened, PDF streams unpacked."""
    if raw[:4] == b"PK\x03\x04" and depth < 4:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                return "\n".join(name + "\n" + readable(archive.read(name), depth + 1) for name in archive.namelist())
        except zipfile.BadZipFile:
            """Read as plain bytes instead."""
    if raw[:5] == b"%PDF-":
        return pdf_text(raw)
    return raw.decode("utf-8", "replace")


class Answer:
    def __init__(self, route, url, status, headers, raw):
        self.route, self.url, self.status, self.raw = route, url, status, raw
        self.text = "\n".join(f"{name}: {value}" for name, value in headers.items()) + "\n" + readable(raw)

    @property
    def json(self):
        try:
            return json.loads(self.raw)
        except ValueError:
            return None


def fetch(http, route, url, params, method="GET", body=None, listen=1.0, wait=30):
    """One answer. A stream of events is read for a moment only."""
    raw, status, headers = b"", 0, {}
    if route.endswith(("/activity/stream", "/stream/sse/{project_id}")):
        wait = 5
    try:
        with http.stream(
            method, SERVER + url, params=params, json=body, timeout=httpx.Timeout(wait, read=wait)
        ) as answer:
            status, headers = answer.status_code, dict(answer.headers)
            endless = "event-stream" in headers.get("content-type", "")
            if endless:
                answer.request.extensions["timeout"]["read"] = listen
            end = time.monotonic() + (listen if endless else wait)
            for piece in answer.iter_bytes():
                raw += piece
                if time.monotonic() > end:
                    break
    except httpx.TransportError:
        """What came before is still worth reading."""
    return Answer(route, url, status, headers, raw)


class Reader:
    """Fills IDs and questions into the routes of the API and reads them all."""

    def __init__(self):
        self.values = {}

    def learn(self, name, value, where=""):
        """``where`` is a part of the path for names that mean different things on different routes."""
        if value:
            self.values[name, where] = value

    def value(self, name, path, given):
        special = [
            (len(where), value)
            for (key, where), value in self.values.items()
            if key == name and where and where in path
        ]
        if special:
            return max(special, key=lambda one: one[0])[1]
        return given.get(name) or self.values.get((name, ""))

    def urls(self, route, contexts):
        """Every different (url, params) of a route over the given IDs, or nothing if one is unknown."""
        path = route["path"]
        found = {}
        for given in contexts:
            url, params = path, {}
            for one in route["params"]:
                if one["in"] == "header":
                    continue
                known = self.value(one["name"], path, given)
                if one["in"] == "path":
                    if not known:
                        url = None
                        break
                    url = url.replace("{%s}" % one["name"], str(known))
                elif known and (one.get("required") or one["name"] in ("project_id", "run_id")):
                    params[one["name"]] = known
                elif one.get("required"):
                    url = None
                    break
            for extra in ASKED.get(path.removeprefix("/api/v1/"), ({},)) if url else ():
                filled = {
                    name: self.value(value[1:], path, given) if str(value).startswith("$") else value
                    for name, value in extra.items()
                }
                if all(value is not None for value in filled.values()):
                    found[url, json.dumps(params | filled, sort_keys=True)] = (url, params | filled)
        return list(found.values())

    def jobs(self, contexts, wanted=lambda route: True):
        return [
            (route["path"], url, params)
            for route in ROUTES
            if route["method"] == "GET" and route["path"] not in NEVER and wanted(route)
            for url, params in self.urls(route, contexts)
        ]


# These would end a session, sign somebody in elsewhere or only hand out installers; the last one takes
# longer with every project that was ever deleted.
NEVER = {
    "/api/v1/sso/slo",
    "/api/v1/sso/oidc/login",
    "/api/v1/sso/oidc/callback",
    "/api/v1/sdk/{lang}",
    "/api/v1/sdk/cli/{filename}",
    "/api/v1/admin/storage/deleted-projects",
}

# Questions that a route needs, or that make it show more. "$name" stands for a known value.
WINDOW = {"days": 30}
ASKED = {
    "analytics/chart-data": [
        {"group_by": name, "metric": "executions", **WINDOW} for name in ("suite", "branch", "error_signature")
    ]
    + [{"group_by": "test", "metric": "failures", "top_n": 50, **WINDOW}],
    "analytics/chart-data/rows": [{"group_by": "suite", "metric": "executions", "bucket_suite": "steady", **WINDOW}],
    "analytics/heatmap": [
        {"kind": kind, **WINDOW} for kind in ("suite_day", "test_run", "suite_environment", "suite_release")
    ],
    "analytics/coverage-map": [{"depth": 1, **WINDOW}, {"depth": 3, "suite": "steady", **WINDOW}],
    "analytics/execution/suite-history": [{"suite_name": "steady", **WINDOW}],
    "analytics/kind-evidence": [{"test_case_id": "$test_case_id"}],
    "search": [
        {"q": "steady", "search_type": "keyword", "size": 100},
        {"q": "checks", "search_type": "keyword", "size": 100},
    ],
    "search/global": [{"q": ""}, {"q": "steady"}],
    "runs/{run_id}/tests": [{"size": 100}],
    "runs": [{"size": 100}],
    "projects/{project_id}/activity": [{"limit": 100}],
}


def naming(route):
    """Whether a route names results today, or is new. The others are left out where only names and counts are looked at."""
    short = route["path"].removeprefix("/api/v1/")
    return route["path"] not in SLOW and (short in NAMING_TODAY or short not in READ_TODAY)


def enough(answers):
    """Raise unless four in five of the routes that name results today could be read."""
    readable = {answer.route.removeprefix("/api/v1/") for _, answer in answers if answer.status == 200} & set(
        NAMING_TODAY
    )
    if len(readable) < 0.8 * len(NAMING_TODAY):
        raise SetupFailed(f"only {len(readable)} of {len(NAMING_TODAY)} routes could be read")


def read_all(callers, jobs):
    """Read every job as every caller. Gives [(who, Answer)]."""

    def go(work):
        who, http, (route, url, params) = work
        return who, fetch(http, route, url, params)

    with ThreadPoolExecutor(THREADS) as pool:
        return list(pool.map(go, [(who, http, job) for job in jobs for who, http in callers.items()]))


@contextmanager
def setting_up():
    """What fails while data is sent is no measurement: helpers of other tests assert here."""
    try:
        yield
    except AssertionError as error:
        raise SetupFailed(str(error)) from error


def expect_soon(done, trouble, limit=60):
    end = time.monotonic() + limit
    while not done():
        if time.monotonic() > end:
            raise SetupFailed(trouble)
        time.sleep(0.2)


# These look at the whole instance and take seconds; one caller reads them.
SLOW = {
    "/api/v1/projects/{project_id}/export-estimate",
    "/api/v1/projects/{project_id}/reports/analysis",
    "/api/v1/users/{user_id}/erasure-preview",
} | {
    f"/api/v1/{path}"
    for path in (
        "reports/trends/pdf",
        "reports/summary/pdf",
        "reports/summary/xlsx",
        "test-management/plans/{plan_id}/export/pdf",
        "test-management/plans/{plan_id}/export/word",
        "value-metrics/export",
        "value-metrics/by-team",
    )
}
