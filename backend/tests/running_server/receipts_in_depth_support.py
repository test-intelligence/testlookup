"""Uploads in many forms for the receipt promises."""

import io
import json
import zipfile

from api_client import day_before, expect
from keys_in_depth_support import many, post
from keys_support import instant

DAY = day_before(30)
STATES = ("pending", "parsing", "ingesting", "succeeded", "failed")

RICH = {
    "test_name": "pays by card",
    "status": "FAILED",
    "duration_ms": 1200,
    "class_name": "Checkout",
    "suite_name": "shop",
    "error_message": "expected 200, got 500",
    "stack_trace": "at pay (checkout.py:12)",
    "tags": ["smoke", "card"],
    "metadata": {"shard": "1"},
    "started_at": f"{DAY}T10:00:00Z",
    "finished_at": f"{DAY}T10:00:02Z",
    "worker_id": "w1",
    "service_name": "payments",
    "setup_ms": 10,
    "call_ms": 20,
    "teardown_ms": 30,
    "http_exchanges": [{"method": "GET", "url": "https://shop.example.com/pay", "status": 500}],
}
OTHER = {
    "test_name": "pays by cash",
    "status": "BROKEN",
    "duration_ms": 1201,
    "class_name": "Cart",
    "suite_name": "store",
    "error_message": "expected 200, got 501",
    "stack_trace": "at pay (checkout.py:13)",
    "tags": ["smoke"],
    "metadata": {"shard": "2"},
    "started_at": f"{DAY}T10:00:01Z",
    "finished_at": f"{DAY}T10:00:03Z",
    "worker_id": "w2",
    "service_name": "orders",
    "setup_ms": 11,
    "call_ms": 21,
    "teardown_ms": 31,
    "http_exchanges": [{"method": "GET", "url": "https://shop.example.com/pay", "status": 502}],
}


def changed(request, **fields):
    """The same upload with other fields; None leaves one out."""
    part = "json" if "json" in request else "data"
    body = {**request[part], **fields}
    return {**request, part: {name: value for name, value in body.items() if value is not None}}


def with_file(request, raw, name="report.xml"):
    return {**request, "files": {"file": (name, raw, "application/xml")}}


def rewritten(request, write):
    """The same JSON batch in other words."""
    headers = {**request["headers"], "Content-Type": "application/json"}
    return {"url": request["url"], "content": write(request["json"]), "headers": headers}


def backwards(body):
    return json.dumps(dict(reversed(body.items())))


def indented(body):
    return json.dumps(body, indent=3)


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def ids(answer):
    """The task and run of an accepted upload, or None."""
    if answer.status_code != 202:
        return None
    body = answer.json()
    return body["task_id"], body["run_id"]


def send_all(sendings, threads=6):
    """Send (caller, request) pairs at once."""
    return many([lambda caller=caller, request=request: post(caller, request) for caller, request in sendings], threads)


def run_ids(reader, project):
    body = expect(reader.get("runs", project_id=project, size=500), 200).json()
    return {row["id"] for row in body["items"]}


def received(reader, project, kind="run.received"):
    """How often each run is named by the activity of one kind."""
    body = expect(reader.get(f"projects/{project}/activity", limit=200, event_type=kind), 200).json()
    return [row["entity"]["id"] if row.get("entity") else None for row in body["items"]]


def ill_formed(receipt, results=None):
    """What a receipt says that cannot be, in whatever state it is."""
    state, wrong = receipt.get("state"), []
    if state not in STATES:
        return ["an unknown state"]
    ended = state in ("succeeded", "failed")
    times = [receipt.get(name) for name in ("accepted_at", "payload_ready_at", "completed_at")]
    if ended != bool(times[2]):
        wrong.append(f"{state}, {'without' if ended else 'with'} a completion time")
    known = [instant(one) for one in times if one]
    if known != sorted(known) or not times[0]:
        wrong.append(f"{state}, times missing or out of order")
    if (state == "failed") != bool(receipt.get("error")):
        wrong.append(f"{state}, {'without' if state == 'failed' else 'with'} an error")
    if state != "succeeded" and (receipt.get("result") or {}).get("total"):
        wrong.append(f"{state}, with a result")
    if state == "succeeded" and results is not None and (receipt.get("result") or {}).get("total") != results:
        wrong.append("succeeded, but the result does not count what was sent")
    return wrong
