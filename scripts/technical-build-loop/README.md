# TestLookup technical backlog build loop

This loop takes one dependency-ready implementation batch through code and regression edits, fixed component verification, and a local Git checkpoint. It uses the December 11 technical backlog snapshot and starts with CLI verdict scope and completeness, MCP release readiness, then comparison completeness. The queue maps all 41 review items and nine proposals across 44 batches.

The first three batches have fixed checks. Later batches record their dependencies and the test profile or product decision needed to enable them. A local pass proves the selected component checks on one exact candidate. It leaves service-backed tests, hosted CI and release acceptance to the applicable backlog criteria.

## Quick start in PowerShell

Run the following from the TestLookup repository root. Use Python 3.11 or later, Git and the test dependencies for the selected components. Set `$mcpPython` to the interpreter for the MCP tests if those packages use a separate environment. The native Codex CLI requires a configured account for autonomous edits. The patch and verification commands also work from an existing coding session.

```powershell
$src = (git rev-parse --show-toplevel)
$run = Join-Path (Split-Path -Parent $src) ((Split-Path -Leaf $src) + '-technical-build')
$mcpPython = (Get-Command python).Source
Set-Location (Join-Path $src 'scripts/technical-build-loop')

python ./build_loop.py --run-dir $run plan
python ./build_loop.py --run-dir $run init --source $src
python ./build_loop.py --run-dir $run check --batch cli-verdict
python ./build_loop.py --run-dir $run --python-for "mcp=$mcpPython" run --limit 1
```

The run directory is a sibling of the source checkout. `init` creates an isolated candidate at the pinned review commit; that commit must be available locally. If Git cannot fetch from the local source on your host, append `--fetch-url https://github.com/test-intelligence/testlookup.git` to the init command. Use a new run directory and `--base <full-sha>` after reviewing the queue against a different source revision.

After inspecting the first patch, run the next batch with the same command, or omit `--limit 1` to proceed through every ready lane. Use `--batch <id>` to select a specific ready batch. `check` only runs the fixed tests on a clean checkpoint and uses no model. `run` calls `codex exec` and uses your configured account or provider. A native `codex.exe` can be supplied with `run --codex <absolute-path>` when discovery from the normal Windows npm install fails.

## Submit work from an existing coding session

When the standalone editor cannot start, an existing coding session can implement a batch in a separate checkout at the recorded base. Export the product and regression edits together as a Git patch. Use `git add -N` for new files before exporting an unstaged diff. Apply it to the isolated candidate with the same verifier used by the standalone editor.

```powershell
$patch = Join-Path (Split-Path -Parent $src) "cli-verdict.patch"
python ./build_loop.py --run-dir $run run --batch cli-verdict --patch $patch
```

If that batch already exhausted its editor attempts, append `--retry --attempts 1`. The verifier retains the submitted patch and application log alongside the test reports. A failing test preserves the candidate and its previous checkpoint. Submit subsequent corrections as incremental patches against those retained edits. Use the recorded component interpreter overrides for MCP.

## Prepare comparison verification

From the isolated candidate's `frontend` directory, install its locked dependencies in a runtime that supports the repository's local-package symlinks. Use the normal Node versions in the checked-in CI workflow.

```powershell
Push-Location (Join-Path $run 'candidate\frontend')
try {
    npm ci --cache (Join-Path $env:TEMP 'testlookup-loop-npm-cache')
} finally {
    Pop-Location
}
python .\build_loop.py --run-dir $run check --batch comparison-completeness
```

On a Windows host that denies links for `frontend/stubs/elkjs`, use the following command on a fresh candidate. It packs the checked-in stub, runs npm ci against a temporary lockfile copy, verifies installed versions and integrity records against the original lockfile, then checks the installed stub byte for byte. It requires the standard Windows Node.js installation and an empty destination for node_modules. The frontend manifests stay in place.

```powershell
python .\prepare_frontend.py --run-dir $run
```

## Failure, review and resume

| State | Next action |
| --- | --- |
| `READY` | The batch has fixed checks and all listed predecessors have local checkpoint evidence. |
| `LOCAL PASS` | Review the patch in `patches/<batch>.patch` and the independent test reports in `evidence/<batch>/`. Run the remaining acceptance lanes before using it in a PR or release. |
| `RESUME` | Read the active batch's last reason and logs. Running the same command resumes at the recorded batch and keeps the candidate edits. |
| `WAITING` | Complete the named dependencies. |
| `DEFERRED` | Resolve the decision or verification prerequisite recorded in `queue.json`. Add matching fixed verification files and commands before setting `ready` to true. |

Each attempt records its exact base, prompt, Codex output, check output, and JUnit or Vitest JSON. Checkpoint creation verifies that a product file and an exercised regression file changed and that the tested Git tree stayed stable. A test command that fails, omits a report, executes no tests, or reports skips remains blocked. The loop records successful batches with local checkpoint IDs and exports a patch series. The product acceptance tests for the batch remain in the included backlog.

A batch has two attempts by default. After an exhausted batch, fix the runtime or review the retained changes and add a fresh attempt budget explicitly.

```powershell
python .\build_loop.py --run-dir $run plan
python .\build_loop.py --run-dir $run --python-for "mcp=$mcpPython" run --retry --attempts 1 --limit 1
```

Keep the run directory if you want to resume. It contains local state and evidence and is separate from the distributed files. Checkpoints are unsigned local snapshots for patch extraction. Use your ordinary DCO, review, CI and release process for submissions. The runner creates no GitHub jobs, tags, releases or deployments.

## Verification of the loop

```powershell
python .\test_build_loop.py
```

The self-tests use disposable synthetic Git repositories and a stub editor. Patch-mode self-tests also require pytest. They cover checkpoint sequencing and recovery, dependency readiness, retained failures and retries, stale inputs and test-report validation. The product baseline checks remain available individually through `check --batch`.

[Technical implementation backlog](TestLookup_Technical_and_Functional_Implementation_Backlog.md) · [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive)
