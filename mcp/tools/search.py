"""Tools: Global Search — search across all system entities."""

from __future__ import annotations

import re

import client as api  # type: ignore[import]
from parameters import SEARCH_ENTITY_TYPES, SearchEntityTypes, as_list, canonical  # type: ignore[import]
import untrusted  # type: ignore[import]


def _step_match_note(result: dict, query: str) -> str:
    """Best-effort note when a result matched on something other than its
    visible name/suite.

    The keyword search (Phase 3) also matches a test's failing step name /
    assertion message and its error message, but the search payload exposes
    only the test name and suite — not the error message or step text — so we
    cannot tell *which* hidden field matched. Heuristic: if the query text
    isn't visible in the test name or suite, the hit came from the error
    message or step text; note it (without over-asserting which) so the user
    understands why the result surfaced. Empty string when the query is
    plainly visible or absent.
    """
    q = (query or "").strip().lower()
    if not q:
        return ""
    haystack = " ".join(
        str(result.get(k) or "")
        for k in ("test_name", "suite_name")
    ).lower()
    if q not in haystack:
        return " · may match error/step text"
    return ""


def _shown_note(shown: int, total) -> list[str]:  # noqa: ANN001
    """Says so when the rows shown are fewer than the matches counted."""
    if isinstance(total, int) and total > shown:
        return ["", f"*Showing the first {shown} of {total}; narrow the query to see the rest.*"]
    return []


def _parsed_notes(data: dict) -> list[str]:
    """The query parser's notes: which filters were applied, ignored or not searched."""
    parsed = data.get("parsed") if isinstance(data.get("parsed"), dict) else {}
    notes = [note for note in parsed.get("notes") or [] if isinstance(note, str) and note.strip()]
    if not notes:
        return []
    # A note can quote the query back, so it is marked like other echoed text.
    return ["", "**Filters:**", *[f"- {untrusted.inline(note, limit=300)}" for note in notes]]


#: The name other tools give the id of each kind of hit; no tool takes a defect's yet, so it only
#: tells two apart. A suite has no id: its name is its key.
_HIT_ID_NAMES = {
    "test_case": "test_id",
    "test_run": "run_id",
    "defect": "defect_id",
    "flaky_test": "fingerprint",
    "release": "release_id",
}
_RUN_OF_A_TEST = re.compile(r"/runs/([0-9a-fA-F-]{36})/tests/")


def _hit_ids(result: dict) -> str:
    """The ids a follow-up call needs, under the argument names the other tools use.

    Without them a hit was a dead end: a run found by its build number could
    not be opened, because every run tool takes the run's id.
    """
    name = _HIT_ID_NAMES.get(str(result.get("entity_type")))
    value = str(result.get("entity_id") or "")
    if not name or not value:
        return ""
    if name == "fingerprint":
        # The API's id of a flaky test is ``<project id>:<fingerprint>``.
        value = value.rpartition(":")[2]
    ids = [(name, value)]
    if name == "test_id":
        # A test result is read with its run's id, which the hit carries only in its link.
        run = _RUN_OF_A_TEST.match(str(result.get("navigation_url") or ""))
        if run:
            ids.append(("run_id", run[1]))
    if result.get("project_id"):
        ids.append(("project_id", result["project_id"]))
    return "".join(f" · {key}: `{untrusted.short(value, limit=64)}`" for key, value in ids)


def _render_global_search(data: dict, query: str) -> str:
    """Render partial metadata before interpreting an empty item list."""
    items = data.get("items", [])
    counts = data.get("entity_counts", {})
    exact = data.get("counts_are_exact", True)
    partial = data.get("result_status") == "partial"
    failed = ", ".join(data.get("failed_entity_types", []))
    detail = f" Unavailable sources: {failed}." if failed else ""

    if not items:
        if partial:
            return (
                f"No returned results for '{query}', but search was incomplete. "
                f"Totals are lower bounds.{detail}"
            )
        return f"No results for '{query}'."

    suffix = "" if exact else "+"
    lines = [f"## Global Search: '{query}' ({data.get('total', 0)}{suffix} results)"]
    if partial:
        lines.append(f"> Search totals are lower bounds.{detail}")
    if counts:
        lines.append("**Entity counts:** " + ", ".join(f"{k}: {v}" for k, v in counts.items()))
    for result in items:
        lines.append(
            f"- [{untrusted.short(result.get('entity_type'), missing='?')}] "
            f"**{untrusted.inline(result.get('title'), missing='?')}** "
            f"— {untrusted.inline(result.get('subtitle'), missing='')}{_hit_ids(result)}"
        )
    lines += _shown_note(len(items), data.get("total")) + _parsed_notes(data)
    return "\n".join(untrusted.with_notice(lines))


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def search_test_cases(query: str, project_id: str | None = None) -> str:
        """
        Search test cases by name, error message, or suite (legacy
        test-case-only search endpoint).

        The query takes filters as ``key:value`` (quote a value with spaces:
        ``suite:"API Regression"``). This endpoint applies ``status:``
        (passed, failed, error, skipped; one value), ``since:`` (``7d``,
        ``24h`` or ``YYYY-MM-DD``) and ``type:test``; any other known filter
        means nothing is searched. An unknown ``word:value`` is searched as
        text. For the other filters use ``global_search``.

        For the richer status/date-filtered search, use ``search_tests``;
        for cross-entity search use ``global_search``.

        Args:
            query: The words to look for, with any of the filters above.
            project_id: Search this project only (id from list_projects). Without it, every project you can read.
        """
        params = {"q": query, "search_type": "keyword", "size": 15}
        if project_id:
            params["project_id"] = project_id
        data = await api.get(api.path("/api/v1/search"), params=params)
        items = data.get("items", [])
        if not items:
            return f"No test case results for '{query}'."

        lines = [f"## Search Results ({data.get('total', 0)} matches)"]
        for r in items:
            note = _step_match_note(r, query)
            lines.append(
                f"- **{untrusted.inline(r.get('test_name'), missing='?')}** "
                f"— {untrusted.inline(r.get('suite_name'), missing='no suite')} "
                f"[{untrusted.short(r.get('status'), missing='?')}]{note} "
                f"· test_id: `{untrusted.short(r.get('test_case_id'), limit=64)}` "
                f"· run_id: `{untrusted.short(r.get('test_run_id'), limit=64)}`"
            )
        lines += _shown_note(len(items), data.get("total")) + _parsed_notes(data)
        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def global_search(
        query: str, entity_types: SearchEntityTypes | None = None, project_id: str | None = None,
    ) -> str:
        """
        Search across all TestLookup entities: tests, runs, suites, defects, flaky tests, releases.

        The query takes filters as ``key:value`` (keys case-insensitive; quote
        a value with spaces): ``status:`` (passed, failed, error, skipped),
        ``suite:``, ``branch:``, ``env:``, ``type:`` (test, run, suite,
        defect, flaky, release), ``since:`` (``7d``, ``24h`` or
        ``YYYY-MM-DD``), ``release:`` (a release name, version or id in your
        projects) and ``owner:``. Example: ``status:failed suite:"API
        Regression" since:7d checkout``. A kind that cannot apply a filter is
        not searched (e.g. ``branch:`` skips defects), an unknown
        ``word:value`` is searched as text, and the response's ``parsed.notes``
        say what was applied, ignored or not searched.

        Args:
            query: The words to look for, with any of the filters above.
            entity_types: The kinds of thing to search, e.g. ["test_case", "defect"]. Without it, every kind.
            project_id: Search this project only (id from list_projects). Without it, every project you can read.
        """
        params: dict = {"q": query, "size": 15}
        if entity_types:
            # The route reads one comma-separated value.
            params["entity_types"] = ",".join(canonical(as_list(entity_types), SEARCH_ENTITY_TYPES))
        if project_id:
            params["project_id"] = project_id

        data = await api.get(api.path("/api/v1/search/global"), params=params)
        return _render_global_search(data, query)
