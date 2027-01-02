"""The routes of the API, from the reference that CI keeps equal to the code."""

import json
from pathlib import Path

REFERENCE = json.loads(
    (Path(__file__).resolve().parents[3] / "docs/reference/openapi.json").read_text(encoding="utf-8")
)
SCHEMAS = REFERENCE["components"]["schemas"]
ROUTES = [
    {
        "method": method.upper(),
        "path": path,
        "params": about.get("parameters", []),
        #: The schema of each content type that the route takes.
        "body": {kind: one.get("schema", {}) for kind, one in about.get("requestBody", {}).get("content", {}).items()},
    }
    for path, methods in REFERENCE["paths"].items()
    for method, about in methods.items()
    if method in ("get", "post", "put", "patch", "delete")
]
