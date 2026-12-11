---
title: Replace two text-matching MCP test classes with a route test for global_search
labels: [good first issue, mcp, tests]
---

## What

`mcp/tests/test_mcp_server.py` has two classes whose tests read a tool module as text and check that a string appears in it:

- `class TestIntelligenceTools` (lines 202-213) checks `mcp/tools/intelligence.py` for `get_run_intelligence`, `refresh_intelligence` and `/intelligence`.
- `class TestSearchTools` (lines 234-241) checks `mcp/tools/search.py` for `global_search` and `/search/global`.

Four of these five checks are already covered by tests that call the tools. One is not, so this issue has two steps:

1. Add a test that calls `global_search` and checks that it sends `GET /api/v1/search/global`.
2. Remove both classes.

## Why it helps

A text match passes as long as the string is somewhere in the file. Two of these checks cannot fail for the mistake they are named after: `/intelligence` appears in two paths, and `global_search` also appears in docstrings and in a helper's name.

The one check that still does a job is `test_calls_global_search_endpoint`. If `global_search` were sent to `/api/v1/search` (the older test-case search that `search_test_cases` uses, `mcp/tools/search.py:105`), no other test would fail. The tests that call `global_search` answer on any path, and the route check at `mcp/tests/test_mcp_tool_paths_stay_on_their_route.py:193` only requires that the path is some backend route. A test that looks at the request closes that gap properly.

## Where to start

- Step 1. Add the test to `mcp/tests/test_mcp_open_findings.py`, in the search section (from line 150). Use the `mcp_request` fixture (lines 33-56): give it a fake backend that records `request.method`, `request.url.path` and `request.url.params`, call `global_search` with `{"query": "checkout"}`, and assert one `GET` to `/api/v1/search/global` with `q=checkout`. Test to copy: `mcp/tests/test_mcp_run_rest_parity.py:185-202`, which checks the method and path inside its fake backend.
- Check that the new test does its job: change the path at `mcp/tools/search.py:144` to `/api/v1/search`, run the tests and see only your test fail. Then put the path back.
- Step 2. Delete both classes from `mcp/tests/test_mcp_server.py`. Keep `TestToolModules` and `TestServerRegistration`.
- `TestDeepTools` sits between the two classes and is removed by the starter issue `12-mcp-remove-text-matching-deep-tests.md`. If that has merged, the line numbers above have moved up, and the comment banner "Phase 1: Intelligence Tool Content" (lines 197-199) has no class left under it once you are done: delete the banner too.
- What already covers the other four checks:
  - `mcp/tests/test_mcp_tool_paths_stay_on_their_route.py:249-261` calls `get_run_intelligence` and `refresh_intelligence` and checks the exact method and path of each.
  - `mcp/tests/test_mcp_run_rest_parity.py:71` calls `get_run_intelligence` (the case at line 59) and checks its path and its output.
  - `mcp/tests/test_mcp_tool_catalogue_snapshot.py:42` fails when a tool is removed or renamed.
  - `mcp/tests/test_mcp_open_findings.py:172` and `mcp/tests/test_mcp_search_truthfulness.py:22` call `global_search` and check what it returns.
- Run the tests from the repository root: `pip install -r mcp/requirements.txt pytest`, then `cd mcp && python -m pytest tests -q` (`mcp/README.md:561-565`).
- Checked before this issue was written: with a test like the one in step 1 added and both classes removed, the suite passes (1254 tests before, 1250 after: one added, five removed) and coverage does not drop, so the coverage floor in CI (`.github/workflows/ci.yml:1540-1553`) is not affected.

## Done when

- [ ] A new test calls `global_search` through the MCP server and asserts the method, the path `/api/v1/search/global` and the `q` parameter of the request.
- [ ] That test fails when `mcp/tools/search.py:144` points at `/api/v1/search`. Say in the PR description that you tried it.
- [ ] `class TestIntelligenceTools` and `class TestSearchTools` are gone from `mcp/tests/test_mcp_server.py`.
- [ ] No change to anything under `mcp/tools/`. Changes to the MCP tool surface need discussion first (CONTRIBUTING.md, "PRs that need discussion first").
- [ ] `cd mcp && python -m pytest tests -q` passes.
- [ ] Commits are signed off (`git commit -s`), per CONTRIBUTING.md

No CHANGELOG line is needed: nothing a user can see changes.

## Size

About 1–2 hours; no Docker stack needed. Python 3.11.
