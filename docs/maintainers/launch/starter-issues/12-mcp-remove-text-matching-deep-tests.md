---
title: Remove the text-matching TestDeepTools class from the MCP tests
labels: [good first issue, mcp, tests]
---

## What

`class TestDeepTools` at `mcp/tests/test_mcp_server.py:216-231` has four tests. Each one reads `mcp/tools/deep.py` as text and checks that a string appears in it: the tool names `trigger_deep_analysis`, `get_pipeline_status` and `get_failure_clusters`, and the path `/deep-investigate/`.

Newer tests call the same tools through the real MCP server against a faked backend, so the four text checks no longer protect anything:

- `mcp/tests/test_mcp_run_rest_parity.py:136-254` and `:400-432` call all four deep-investigation tools and check the HTTP method, path, query and body sent, and the text returned.
- `mcp/tests/test_mcp_tool_catalogue_snapshot.py:42` fails when a tool is removed or renamed.
- `mcp/tests/test_mcp_tool_paths_stay_on_their_route.py:193` checks each tool's method and path against the backend API.

## Why it helps

A text match passes as long as the string is somewhere in the file, a comment included. It does not show that the tool is registered or what it sends. With the class gone, the behaviour tests are the one place that says what the deep-investigation tools must do.

## Where to start

- Delete `class TestDeepTools` (lines 216-231) from `mcp/tests/test_mcp_server.py`. Leave two blank lines between `TestIntelligenceTools` and `TestSearchTools`.
- Keep `TestToolModules` (lines 148-168) and `TestServerRegistration` (lines 176-194). They check that the `deep` module exists, has `register()` and is registered in `server.py`. The file's docstring (lines 4-9) describes those checks, so it needs no change.
- Run the tests from the repository root: `pip install -r mcp/requirements.txt pytest`, then `cd mcp && python -m pytest tests -q` (`mcp/README.md:561-565`).
- Checked before this issue was written: with the class removed the suite passes with four fewer tests (1254 before, 1250 after), and `mcp/tools/deep.py` stays at 100% line coverage, so the coverage floor in CI (`.github/workflows/ci.yml:1540-1553`) is not affected.

## Done when

- [ ] `class TestDeepTools` is gone from `mcp/tests/test_mcp_server.py`, and nothing else in the file changes.
- [ ] No change to `mcp/tools/deep.py` or to any other test.
- [ ] `cd mcp && python -m pytest tests -q` passes, with four fewer tests than before.
- [ ] The PR description names the tests that cover each removed check. The list under "What" is enough.
- [ ] Commits are signed off (`git commit -s`), per CONTRIBUTING.md

No CHANGELOG line is needed: nothing a user can see changes.

Out of scope: `TestIntelligenceTools` (lines 202-213) and `TestSearchTools` (lines 234-241) in the same file have the same shape. Nobody has checked yet whether behaviour tests cover everything they check, so leave them in this PR.

## Size

Under an hour; no Docker stack needed. Python 3.11.
