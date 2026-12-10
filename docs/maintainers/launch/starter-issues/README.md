# Starter issue drafts

Eleven of these twelve drafts were created as GitHub issues on 10 December 2026; the table gives the issue for each. Draft 10 was not posted, and draft 12 was written to replace it (see the notes below).

Each file has a front-matter `title` and `labels`, then the issue body. The drafts cite paths and line numbers as of commit `347f5abd`. Before posting, drafts 01 to 11 were checked against `main` at `e5e98181` and the moved line numbers were corrected in the issue text, so **the issue on GitHub is the current version** and the file here keeps the older numbers. Draft 12 was written against `main` at `82b25d52` and posted as it stands.

Labels: the area labels `backend`, `frontend`, `cli`, `sdk`, `samples`, `mcp`, `tests` and `go` were created on GitHub for these issues. The drafts' `docs` label was posted as the existing `documentation` label, and `javascript` already existed.

| File | Issue | Title | Labels | Area | Size |
|---|---|---|---|---|---|
| [01-cli-output-alias.md](01-cli-output-alias.md) | [#634](https://github.com/test-intelligence/testlookup/issues/634) | Accept --output on the five CLI commands that only take --format | good first issue, cli | CLI (`cli/`) | 1–2 hours |
| [02-docs-cli-json-only-commands.md](02-docs-cli-json-only-commands.md) | [#635](https://github.com/test-intelligence/testlookup/issues/635) | List the --json-only CLI commands in the CLI README output section | good first issue, documentation, cli | Docs (`cli/README.md`) | 1 hour |
| [03-frontend-history-timeline-attempts.md](03-frontend-history-timeline-attempts.md) | [#636](https://github.com/test-intelligence/testlookup/issues/636) | Use the shared retry helper in the test history timeline | good first issue, frontend, bug | Frontend (`frontend/`) | 1–2 hours |
| [04-backend-parser-timing-unit-tests.md](04-backend-parser-timing-unit-tests.md) | [#637](https://github.com/test-intelligence/testlookup/issues/637) | Add unit tests for set_case_timing and epoch_ms | good first issue, backend, tests | Backend (`backend/`) | 1–2 hours |
| [05-backend-samples-parse-test.md](05-backend-samples-parse-test.md) | [#638](https://github.com/test-intelligence/testlookup/issues/638) | Test that every file in samples/ is detected and parsed | good first issue, backend, samples, tests | Backend + samples | Half a day |
| [06-samples-pytest-json-report.md](06-samples-pytest-json-report.md) | [#639](https://github.com/test-intelligence/testlookup/issues/639) | Add a pytest-json-report sample to samples/ | good first issue, samples | Samples (`samples/`) | 1–2 hours |
| [07-samples-nunit3.md](07-samples-nunit3.md) | [#640](https://github.com/test-intelligence/testlookup/issues/640) | Add an NUnit 3 XML sample to samples/ | good first issue, samples | Samples (`samples/`) | 1–2 hours |
| [08-go-nil-safe-test-reporter.md](08-go-nil-safe-test-reporter.md) | [#641](https://github.com/test-intelligence/testlookup/issues/641) | Make the Go TestReporter safe to call when reporting is off | good first issue, sdk, go, bug | Go SDK (`client/go/`) | 1–2 hours |
| [09-js-jest-sample-project.md](09-js-jest-sample-project.md) | [#642](https://github.com/test-intelligence/testlookup/issues/642) | Add a Jest sample project under client/examples/js | good first issue, sdk, javascript | JS SDK examples (`client/examples/`) | Half a day |
| [10-mcp-deep-tools-tests.md](10-mcp-deep-tools-tests.md) | Not posted; replaced by 12 | Add behaviour tests for the deep-investigation MCP tools | good first issue, mcp, tests | MCP (`mcp/`) | 1–2 hours |
| [11-docs-vscode-mcp-setup.md](11-docs-vscode-mcp-setup.md) | [#643](https://github.com/test-intelligence/testlookup/issues/643) | Add a VS Code section to the agent cookbook's MCP setup | good first issue, documentation, mcp | Docs (`user-guide/`) | 1–2 hours |
| [12-mcp-remove-text-matching-deep-tests.md](12-mcp-remove-text-matching-deep-tests.md) | [#645](https://github.com/test-intelligence/testlookup/issues/645) | Remove the text-matching TestDeepTools class from the MCP tests | good first issue, mcp, tests | MCP (`mcp/`) | Under an hour |

Notes for the maintainer:

- **10 was not posted because its work is already on `main`.** `mcp/tests/test_mcp_run_rest_parity.py` now calls all four deep-investigation tools through a mock backend and asserts each item in the draft's "Done when" list: the request path, query and body, the empty-list messages, the truncated error and root-cause text, the omitted optional lines, and the "already in progress" branch. `mcp/tools/deep.py` was also rewritten after the draft, so its cited lines no longer match. What is left is small: the `TestDeepTools` class in `mcp/tests/test_mcp_server.py` still checks the tools by matching source text, which the behaviour tests make redundant. Draft 12 ([#645](https://github.com/test-intelligence/testlookup/issues/645)) asks for that class to be removed.
- 06 and 07 can use the test from 05 once it has merged. Each says so, and each also works on its own.
- 07 ends with a note that the same steps work for TRX and xUnit.net v2. Robot Framework, Cucumber and TestNG also have parsers and no sample (`samples/README.md:19`), so they can become further issues of the same shape.
- None of these needs the full Docker stack. 09 and 11 have an optional end-to-end check against a running instance.
