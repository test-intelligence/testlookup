"""The schema, AI dispatch and streaming docs describe the code that exists.

Three statements had outlived the code they described:

* ``architecture/DATABASE_SCHEMA.md`` did not name eight declared tables.
  ``scripts/gen_schema_docs.py --check`` reported them, and nothing ran it.
* ``architecture/INGESTION_SCALE.md`` and the schema doc described an AI
  pipeline debouncer (``services/ai_pipeline_debouncer.py``, the Redis key
  ``ai_pipeline_queue:{project_id}``). Neither exists: ``finalize_run()`` stages
  the pipeline in ``run_downstream_outbox`` and a beat task relays it.
* ``docs/api/README.md`` said the live-session SSE route takes the access
  token as a ``token`` query parameter. The route refuses one with 400.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "backend"
SCHEMA_DOC = REPO_ROOT / "architecture" / "DATABASE_SCHEMA.md"
SCALE_DOC = REPO_ROOT / "architecture" / "INGESTION_SCALE.md"
API_README = REPO_ROOT / "docs" / "api" / "README.md"
EXTRACTOR = REPO_ROOT / "scripts" / "gen_schema_docs.py"

#: Names of the removed debouncer's module and Redis key.
REMOVED_NAMES = ("ai_pipeline_debouncer", "ai_pipeline_queue")
#: History may name what was removed.
HISTORY = {"CHANGELOG.md"}


def _need(*paths: Path) -> None:
    for path in paths:
        if not path.exists():
            pytest.skip(f"{path.relative_to(REPO_ROOT).as_posix()} not present in this checkout")


def _tracked_markdown() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "*.md"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available in this checkout")
    return [line.strip() for line in out.splitlines() if line.strip()]


def test_every_declared_table_is_named_in_the_schema_doc() -> None:
    _need(SCHEMA_DOC, EXTRACTOR)
    spec = importlib.util.spec_from_file_location("gen_schema_docs", EXTRACTOR)
    assert spec is not None and spec.loader is not None
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)

    tables = extractor.extract()
    assert len(tables) > 100, "the extractor found too few tables to be reading the models"
    doc = SCHEMA_DOC.read_text(encoding="utf-8")
    missing = sorted(table.name for table in tables if f"`{table.name}`" not in doc)
    assert not missing, (
        "architecture/DATABASE_SCHEMA.md does not name these declared tables "
        f"(add a row under 'Current-schema additions'): {missing}"
    )


def test_no_shipped_doc_names_the_removed_debouncer() -> None:
    if (BACKEND / "app" / "services" / "ai_pipeline_debouncer.py").exists():
        pytest.skip("a debouncer module exists again: this guard needs rewriting")
    named = [
        f"{path}: {name}"
        for path in _tracked_markdown()
        if path not in HISTORY
        for name in REMOVED_NAMES
        if name in (REPO_ROOT / path).read_text(encoding="utf-8", errors="replace")
    ]
    assert not named, f"docs name the removed AI pipeline debouncer: {named}"


def test_the_scale_doc_names_the_dispatch_the_worker_schedules() -> None:
    _need(SCALE_DOC)
    schedule = (BACKEND / "app" / "worker" / "celery_app.py").read_text(encoding="utf-8")
    assert '"app.worker.tasks.relay_run_downstream_outbox"' in schedule
    doc = SCALE_DOC.read_text(encoding="utf-8")
    for name in ("run_downstream_outbox", "relay_run_downstream_outbox", "agent_pipeline"):
        assert name in doc, f"architecture/INGESTION_SCALE.md no longer names {name}"


def test_the_api_readme_sends_the_live_sse_token_in_a_header() -> None:
    _need(API_README)
    route = (BACKEND / "app" / "routers" / "stream.py").read_text(encoding="utf-8")
    assert '"token" in request.query_params' in route, (
        "the live-session SSE route no longer refuses a token query parameter: "
        "update docs/api/README.md and this guard together"
    )
    wrong = [
        line[:120]
        for line in API_README.read_text(encoding="utf-8").splitlines()
        if "live-session sse" in line.lower()
        and "query parameter" in line
        and "refused" not in line
    ]
    assert not wrong, f"docs/api/README.md says the SSE token goes in the URL: {wrong}"
