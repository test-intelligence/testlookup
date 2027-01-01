"""Bounded J09 diagnostics. Never copy raw URLs, model text or errors to a report."""

import json
import re

PROPERTY = "case-generation"
CASES = "/api/v1/test-management/cases/"
ROUTES = {
    ("GET", "/api/v1/feature-flags/knowledge_rag/status"): "flag",
    ("POST", CASES + "rag-retrieve"): "retrieve",
    ("POST", CASES + "rag-generate"): "grounded",
    ("POST", CASES + "ai-generate"): "typed",
    ("POST", CASES + "ai-generate/async"): "enqueue",
}
REFUSALS = {
    "Knowledge RAG feature is not enabled": "paused",
    "Knowledge RAG feature is not enabled. Enable it from Admin → AI → AI configuration.": "paused",
    # The sentence of a deployment from before issue 991, when the menu path read "Settings".
    "Knowledge RAG feature is not enabled. Enable it from Settings > AI Configuration.": "paused",
    "provider returned no test cases": "empty",
    "test case generation provider is unavailable": "model_unavailable",
    "test case generation timed out": "model_timeout",
    "Knowledge retrieval timed out": "index_timeout",
    "Knowledge retrieval is temporarily unavailable": "index_unavailable",
}
REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
OPERATIONS = {*ROUTES.values(), "worker"}
STATES = {*REFUSALS.values(), "other", "enabled", "disabled", "success", "failure", "queued"}


def record(response, properties):
    """HTTPX response hook for disposable clients, including the in-flight request."""
    request = response.request
    op = ROUTES.get((request.method, request.url.path))
    if request.method == "GET" and request.url.path.startswith(CASES + "ai-task/"):
        op = "worker"
    if not op:
        return
    try:
        data = json.loads(response.read())
    except ValueError:
        data = None
    if not isinstance(data, dict):
        data = {}
    if op == "worker" and data.get("status") == "pending":
        return
    state = "other"
    if isinstance(data.get("detail"), str):
        state = REFUSALS.get(data["detail"], "other")
    elif op == "flag" and type(data.get("enabled")) is bool:
        state = "enabled" if data["enabled"] else "disabled"
    elif data.get("status") in ("success", "failure", "queued"):
        state = data["status"]
    result = data.get("result") if op == "worker" else data
    identifier = response.headers.get("x-request-id", "")
    item = {"op": op, "http": response.status_code, "state": state}
    if REQUEST_ID.fullmatch(identifier):
        item["request_id"] = identifier
    for key in ("test_cases", "created_ids", "citations", "chunks"):
        if isinstance(result, dict) and isinstance(result.get(key), list):
            item[key] = len(result[key])
    properties.append((PROPERTY, json.dumps(item)))


def events(properties):
    """Check the JUnit boundary independently before publishing any property."""
    rows = []
    for name, raw in properties:
        if name != PROPERTY or not isinstance(raw, str) or len(raw) > 512:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(data, dict) or type(data.get("http")) is not int or not 100 <= data["http"] <= 599:
            continue
        if not isinstance(data.get("op"), str) or data["op"] not in OPERATIONS:
            continue
        if not isinstance(data.get("state"), str) or data["state"] not in STATES:
            continue
        row = {key: data[key] for key in ("op", "http", "state")}
        if isinstance(data.get("request_id"), str) and REQUEST_ID.fullmatch(data["request_id"]):
            row["request_id"] = data["request_id"]
        for key in ("test_cases", "created_ids", "citations", "chunks"):
            if type(data.get(key)) is int and 0 <= data[key] <= 10000:
                row[key] = data[key]
        rows.append(row)
        if len(rows) == 64:
            break
    return rows
