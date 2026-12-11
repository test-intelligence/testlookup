"""Run verified local TestLookup implementation batches in an isolated Git clone."""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET

PACKAGE = Path(__file__).resolve().parent
BRANCH = "testlookup-build-loop"
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
STORY = re.compile(r"^### (TL-[RAUOCXE]\d{2}) [·-] ", re.M)
GIT_ID = re.compile(r"[0-9a-f]{40}\Z")
CHECKPOINT_IDENTITY = {
    "GIT_AUTHOR_NAME": "TestLookup local checkpoint",
    "GIT_AUTHOR_EMAIL": "checkpoint@localhost",
    "GIT_COMMITTER_NAME": "TestLookup local checkpoint",
    "GIT_COMMITTER_EMAIL": "checkpoint@localhost",
}


class LoopError(Exception):
    """An actionable preflight or execution blocker."""


def atomic_json(path, data):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, indent=2, ensure_ascii=False)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@contextlib.contextmanager
def exclusive(root):
    with (root / "run.lock").open("a+b") as lock:
        if not lock.tell():
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LoopError(f"Another process owns {root}") from exc
        yield


def safe_child(root, relative):
    destination = (root / relative).resolve()
    if Path(relative).is_absolute() or not destination.is_relative_to(root):
        raise LoopError(f"Path must stay inside the candidate: {relative}")
    return destination


def load_plan(queue_path, backlog_path):
    queue = read_json(queue_path)
    if queue.get("version") != 1 or not isinstance(queue.get("batches"), list):
        raise LoopError("Expected queue version 1 with a batches list")
    by_story = {}
    backlog = backlog_path.read_text(encoding="utf-8-sig")
    headings = list(STORY.finditer(backlog))
    for index, heading in enumerate(headings):
        stop = headings[index + 1].start() if index + 1 < len(headings) else len(backlog)
        section = re.split(r"^## ", backlog[heading.start():stop], maxsplit=1, flags=re.M)[0]
        if heading[1] in by_story:
            raise LoopError(f"Repeated section for {heading[1]}")
        by_story[heading[1]] = section.strip()
    batches = {}
    assigned = set()
    for batch in queue["batches"]:
        name = batch["id"]
        if not ID.fullmatch(name) or name in batches:
            raise LoopError(f"Invalid or repeated batch ID: {name}")
        items = batch["items"]
        if not items or len(set(items)) != len(items) or set(items) & assigned:
            raise LoopError(f"Missing or repeated backlog IDs in {name}")
        if any(item not in by_story for item in items):
            raise LoopError(f"Unknown backlog ID in {name}")
        assigned.update(items)
        if batch["ready"] and (not batch["checks"] or not batch.get("test_paths")):
            raise LoopError(f"Ready batch {name} needs fixed checks and test paths")
        labels = set()
        for check in batch["checks"]:
            argv = check["argv"]
            label = check["label"]
            if label in labels or not argv or not all(isinstance(x, str) and x for x in argv):
                raise LoopError(f"Invalid or duplicate check in {name}: {label}")
            labels.add(label)
            if argv[:3] == ["{python}", "-m", "pytest"]:
                if not any("test_" in x or x.startswith("tests/") for x in argv[3:]):
                    raise LoopError(f"{name}: pytest requires explicit test targets")
            elif argv[0] != "node" or "vitest" not in " ".join(argv):
                raise LoopError(f"{name}: check must use pytest or Vitest with executed-test reporting")
        batches[name] = batch
    if assigned != set(by_story):
        raise LoopError(f"Backlog items missing from queue: {', '.join(sorted(set(by_story) - assigned))}")
    seen = set()
    remaining = list(batches.values())
    while remaining:
        start = len(remaining)
        for batch in remaining[:]:
            dependencies = set(batch["depends_on"])
            if dependencies - batches.keys():
                raise LoopError(f"Unknown dependency for {batch['id']}")
            if dependencies <= seen:
                seen.add(batch["id"])
                remaining.remove(batch)
        if len(remaining) == start:
            raise LoopError("Batch dependency cycle")
    return batches, by_story


def git(repo, *args, data=None, env=None, binary=False):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        check=False,
    )
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        raise LoopError(f"Git {args[0]} failed: {message}")
    return result.stdout if binary else result.stdout.decode("utf-8", errors="replace").strip()


def head(candidate):
    if git(candidate, "symbolic-ref", "--short", "HEAD") != BRANCH:
        raise LoopError(f"Expected the isolated {BRANCH} branch")
    return git(candidate, "rev-parse", "HEAD")


def initialize(root, source, base, fetch_url=None):
    if fetch_url and (not fetch_url.startswith("https://") or "@" in fetch_url):
        raise LoopError("Use a public HTTPS URL for --fetch-url")
    if not GIT_ID.fullmatch(base):
        raise LoopError("Supply a full 40-character commit SHA")
    if source == root or source in root.parents or root in source.parents:
        raise LoopError("Place the run directory outside the source repository")
    if git(source, "rev-parse", f"{base}^{{commit}}") != base:
        raise LoopError("The exact base commit is unavailable from the source repository")
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        candidate = root / "candidate"
        if (root / "state.json").exists() or candidate.exists():
            raise LoopError("Run directory is initialized or has an incomplete candidate. Choose a new directory")
        candidate.mkdir()
        git(candidate, "init", "-q")
        git(candidate, "-c", "protocol.file.allow=always", "fetch", "--no-tags", "--depth=1", fetch_url or source.as_posix(), base)
        git(candidate, "switch", "-q", "-c", BRANCH, "FETCH_HEAD")
        if head(candidate) != base or git(candidate, "status", "--porcelain", "--untracked-files=all"):
            raise LoopError("Isolated candidate checkout did not match the requested base")
        atomic_json(root / "state.json", {"version": 1, "base": base, "head": base, "completed": {}, "active": None})
    print(f"Initialized {base} in {candidate}")


def status_for(batch, state):
    name = batch["id"]
    if name in state["completed"]:
        return "LOCAL PASS", state["completed"][name]["commit"][:12]
    if state["active"] and state["active"]["id"] == name:
        active = state["active"]
        return "IN PROGRESS" if active.get("interrupted") else "RESUME", active.get("reason", "Attempt reserved")
    if not batch["ready"]:
        return "DEFERRED", batch.get("reason", "Verification or product decision pending")
    missing = [x for x in batch["depends_on"] if x not in state["completed"]]
    if missing:
        return "WAITING", "Depends on " + ", ".join(missing)
    return "READY", ""


def print_plan(batches, state):
    print("Completed checkpoints record local component evidence only.")
    for batch in batches.values():
        status, reason = status_for(batch, state)
        description = f" ({reason})" if reason else ""
        print(f"{status:11} {batch['id']}: {', '.join(batch['items'])}{description}")


def subprocess_env(candidate):
    env = os.environ.copy()
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONHOME"):
        env.pop(key, None)
    module_roots = [candidate / name for name in ("backend", "cli", "client/python")]
    env["PYTHONPATH"] = os.pathsep.join(str(path) for path in module_roots if path.is_dir())
    env["PYTHONUTF8"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run_logged(command, cwd, log, timeout, prompt=None, env=None):
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    with log.open("wb") as output:
        output.write(("$ " + " ".join(command) + "\n").encode())
        output.flush()
        try:
            with subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                **options,
            ) as child:
                try:
                    child.communicate(prompt.encode("utf-8") if prompt is not None else None, timeout=timeout)
                    return child.returncode
                except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                    if os.name == "nt":
                        killed = subprocess.run(
                            ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                            stdout=output,
                            stderr=subprocess.STDOUT,
                            check=False,
                        )
                        if killed.returncode and child.poll() is None:
                            child.kill()
                    else:
                        try:
                            os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    child.wait()
                    if isinstance(exc, KeyboardInterrupt):
                        raise
                    output.write(f"\nTimed out after {timeout} seconds.\n".encode())
                    return 124
        except OSError as exc:
            output.write(f"\nUnable to start process: {exc}\n".encode())
            return 127


def resolve_codex(explicit):
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file() or (os.name == "nt" and path.suffix.lower() != ".exe"):
            raise LoopError("Use --codex with the path to the native Codex executable")
        return str(path)
    if os.name != "nt":
        path = shutil.which("codex")
    else:
        path = shutil.which("codex.exe")
        shim = shutil.which("codex.cmd")
        if not path and shim:
            vendor = Path(shim).parent / "node_modules" / "@openai" / "codex" / "node_modules"
            matches = list(vendor.glob("@openai/codex-win32-*/vendor/*/bin/codex.exe"))
            if len(matches) == 1:
                path = str(matches[0])
    if not path:
        raise LoopError("Codex CLI unavailable. Install it or set --codex")
    return path


def verify_count(path, pytest):
    if not path.is_file():
        return "check did not produce its required test report"
    if pytest:
        cases = ET.parse(path).getroot().findall(".//testcase")
        skipped = sum(case.find("skipped") is not None for case in cases)
        failed = sum(case.find("failure") is not None or case.find("error") is not None for case in cases)
        passed = len(cases) - skipped - failed
    else:
        results = read_json(path)
        passed = results["numPassedTests"]
        skipped = results["numPendingTests"] + results.get("numTodoTests", 0)
        failed = results["numFailedTests"]
    if passed <= 0 or skipped or failed:
        return f"expected executed passing tests with no skips: {passed} passed, {skipped} skipped, {failed} failed"
    return None


def verify(candidate, batch, evidence, args):
    for index, check in enumerate(batch["checks"], 1):
        log = evidence / f"check-{index}.log"
        pytest = check["argv"][0] == "{python}"
        result = evidence / (f"pytest-{index}.xml" if pytest else f"vitest-{index}.json")
        python = args.python_by_dir.get(check["cwd"], args.python)
        cmd = [python if part == "{python}" else part for part in check["argv"]]
        if pytest:
            cmd += [f"--junitxml={result}"]
        else:
            cmd += ["--reporter=json", f"--outputFile={result}"]
        print(f"  Checking {check['label']}", flush=True)
        rc = run_logged(cmd, safe_child(candidate, check["cwd"]), log, args.check_timeout, env=subprocess_env(candidate))
        if rc != 0:
            return f"{check['label']} exited {rc}. See {log}"
        try:
            bad = verify_count(result, pytest)
        except (ValueError, KeyError, ET.ParseError) as exc:
            bad = f"invalid test report: {exc}"
        if bad:
            return f"{check['label']}: {bad}. See {log}"
    return None

def ready_runtime(candidate, batch, args):
    checked = set()
    for check in batch["checks"]:
        cwd = safe_child(candidate, check["cwd"])
        if check["argv"][0] == "{python}":
            python = args.python_by_dir.get(check["cwd"], args.python)
            if python in checked:
                continue
            checked.add(python)
            interpreter = shutil.which(python)
            if not interpreter:
                raise LoopError(f"Python interpreter unavailable: {python}")
            try:
                probe = subprocess.run([interpreter, "-c", "import pytest"], cwd=cwd,
                                       env=subprocess_env(candidate), capture_output=True,
                                       timeout=30, check=False)
            except subprocess.TimeoutExpired as exc:
                raise LoopError(f"Python verification runtime timed out: {python}") from exc
            if probe.returncode:
                raise LoopError(f"Install pytest in the verification environment for {check['cwd']}")
        elif not shutil.which("node") or not safe_child(cwd, check["argv"][1]).is_file():
            raise LoopError(f"Install the frontend lockfile dependencies in {cwd} before this batch")


def checkpoint(root, state, active, candidate):
    if head(candidate) not in {active["base"], active["checkpoint"]}:
        raise LoopError("Candidate branch changed during checkpoint")
    if head(candidate) == active["base"]:
        if git(candidate, "write-tree") != active["tree"]:
            raise LoopError("Index changed after verification. Restore the verified index before resuming")
        if git(candidate, "diff", "--name-only") or git(candidate, "ls-files", "--others", "--exclude-standard"):
            raise LoopError("Working files changed after verification. Restore them before resuming")
        git(candidate, "update-ref", "HEAD", active["checkpoint"], active["base"])
    if git(candidate, "status", "--porcelain", "--untracked-files=all"):
        raise LoopError("Candidate is dirty after copying the checkpoint")
    patch = root / "patches" / (active["id"] + ".patch")
    patch.parent.mkdir(exist_ok=True)
    patch.write_bytes(git(candidate, "format-patch", "-1", "--stdout", active["checkpoint"], binary=True))
    state["head"] = active["checkpoint"]
    state["completed"][active["id"]] = {
        "commit": active["checkpoint"],
        "base": active["base"],
        "attempts": active["attempts"],
        "evidence": active["evidence"],
        "patch": str(patch.relative_to(root)),
        "plan": active["plan"],
    }
    state["active"] = None
    atomic_json(root / "state.json", state)
    print(f"LOCAL PASS {active['id']} at {state['head'][:12]} · {patch}", flush=True)


def batch_hash(batch, stories):
    return fingerprint([batch, [stories[item] for item in batch["items"]]])


def prompt_for(batch, stories, active):
    items = "\n\n".join(stories[item] for item in batch["items"])
    tests = "\n".join(f"- {x}" for x in batch["test_paths"])
    reason = active.get("reason", "First attempt.")
    return f"""Implement this one TestLookup maintenance batch in the current disposable candidate.

Batch {batch['id']}: {batch['title']}
Base {active['base']}. Previous attempt outcome: {reason}

Read repository AGENTS.md, the applicable TestLookup QA instructions, code and existing tests.
Reuse normal entry points. Add the distinguishing synthetic regression and a healthy control
in one or more of these independently verified files:
{tests}
When feasible run the new test on the pre-fix behavior, then run it again on the fix.
Report what you ran, the expected and observed results, and any unmet acceptance criteria.
Use local synthetic fixtures. Work only on these backlog items. Keep existing gates, security
checks and caller compatibility. Leave files uncommitted for the separate verifier.
Use no deployed services, release workflows, pushes, network probes or external writes.
If the issue was already fixed or depends on a decision or unavailable capability, report the
reason and stop. Do not turn an unavailable run or missing test into a passing result.

{items}
"""


def stage(candidate, batch, base):
    if head(candidate) != base:
        raise LoopError("The candidate HEAD moved. Only the loop may checkpoint")
    # Capture exactly what is subsequently tested, including added regression files.
    git(candidate, "add", "--all")
    paths = git(candidate, "diff", "--cached", "--no-renames", "--name-only", "-z", binary=True)
    files = [path.decode("utf-8") for path in paths.split(b"\0") if path]
    if not files:
        return None, "No candidate changes. Confirm the issue still exists or review an upstream fix"
    if any(path.startswith((".github/", ".gitmodules", ".githooks/", ".codex/")) for path in files):
        return None, "Enabled implementation lane changed repository automation or integration policy"
    test_edit = [p for p in files if any(fnmatch.fnmatchcase(p, pattern) for pattern in batch["test_paths"])]
    if not test_edit or not any(p not in test_edit and "/tests/" not in f"/{p}" for p in files):
        return None, "Expected a product change and a regression edit in a fixed verification file"
    return git(candidate, "write-tree"), None


def run_loop(root, batches, stories, args):
    state_file = root / "state.json"
    candidate = root / "candidate"
    patch_file = getattr(args, "patch", None)
    if patch_file and (not args.batch or not patch_file.is_file() or
                       patch_file.resolve().is_relative_to(candidate.resolve())):
        raise LoopError("--patch requires --batch and an existing patch outside the candidate")
    with exclusive(root):
        state = read_json(state_file)
        for name, done in state["completed"].items():
            if name not in batches or batch_hash(batches[name], stories) != done["plan"]:
                raise LoopError(f"Plan for completed batch {name} changed. Start a new run for different work")
        if args.retry:
            resume = state["active"]
            if not resume or resume.get("checkpoint") or resume["attempts"] < resume["cap"]:
                raise LoopError("--retry applies to an exhausted active batch")
            if args.batch and args.batch != resume["id"]:
                raise LoopError(f"Resume {resume['id']} before selecting another batch")
            if resume["id"] not in batches or batch_hash(batches[resume["id"]], stories) != resume["plan"]:
                raise LoopError("Active batch plan changed. Restore the original plan before resuming")
            resume["cap"] = resume["attempts"] + args.attempts
            atomic_json(state_file, state)
        completed_this_run = 0
        executor = None
        while args.limit is None or completed_this_run < args.limit:
            active = state["active"]
            if active and active.get("checkpoint"):
                if args.batch and args.batch != active["id"]:
                    raise LoopError(f"Resume {active['id']} before selecting another batch")
                checkpoint(root, state, active, candidate)
                completed_this_run += 1
                if args.batch:
                    return
                continue
            if head(candidate) != state["head"]:
                raise LoopError("Candidate branch differs from the recorded checkpoint")
            if active:
                name = active["id"]
                if args.batch and args.batch != name:
                    raise LoopError(f"Resume {name} before selecting another batch")
                if name not in batches or batch_hash(batches[name], stories) != active["plan"]:
                    raise LoopError("Active batch plan changed. Restore the original plan before resuming")
                batch = batches[name]
            else:
                if git(candidate, "status", "--porcelain", "--untracked-files=all"):
                    raise LoopError("Candidate has changes outside an active batch. Preserve and review them first")
                available = [b for b in batches.values() if status_for(b, state)[0] == "READY"]
                if args.batch:
                    available = [b for b in available if b["id"] == args.batch]
                if not available:
                    print_plan(batches, state)
                    if args.batch and args.batch not in state["completed"]:
                        raise LoopError(f"{args.batch} is not ready")
                    return
                batch = available[0]
                name = batch["id"]
                active = {
                    "id": name, "base": state["head"], "attempts": 0, "cap": args.attempts,
                    "plan": batch_hash(batch, stories),
                }
            if active["attempts"] >= active["cap"]:
                raise LoopError(f"{name} exhausted its attempts. Inspect {active['evidence']} and resume with --retry")
            ready_runtime(candidate, batch, args)
            if not patch_file and executor is None:
                executor = resolve_codex(args.codex)
            prompt = prompt_for(batch, stories, active)
            active["attempts"] += 1
            active["interrupted"] = True
            log_dir = root / "evidence" / name / f"attempt-{active['attempts']:03}"
            active["evidence"] = str(log_dir.relative_to(root))
            active["reason"] = "Attempt was interrupted or still running"
            state["active"] = active
            atomic_json(state_file, state)
            log_dir.mkdir(parents=True, exist_ok=False)
            (log_dir / "request.md").write_text(prompt, encoding="utf-8")
            print(f"{name} attempt {active['attempts']} · {log_dir}", flush=True)
            if patch_file:
                submitted = log_dir / "submission.patch"
                shutil.copyfile(patch_file, submitted)
                log = log_dir / "apply.log"
                rc = run_logged(["git", "apply", "--index", str(submitted)], candidate, log,
                                args.check_timeout, env=subprocess_env(candidate))
                reason = f"Patch application exited {rc}. See {log}" if rc else None
            else:
                command = [
                    executor, "--ask-for-approval", "never", "exec", "--sandbox", "workspace-write",
                    "--ephemeral", "--ignore-user-config", "--json", "-",
                ]
                log = log_dir / "codex.log"
                rc = run_logged(command, candidate, log, args.agent_timeout,
                                prompt=prompt, env=subprocess_env(candidate))
                reason = f"Codex exited {rc}. See {log}" if rc else None
            if not reason:
                tree, reason = stage(candidate, batch, active["base"])
            if not reason:
                reason = verify(candidate, batch, log_dir, args)
                if not reason:
                    verified_tree, reason = stage(candidate, batch, active["base"])
                    if not reason and verified_tree != tree:
                        reason = "Candidate files changed during verification"
            active["interrupted"] = False
            if reason:
                active["reason"] = reason
                atomic_json(state_file, state)
                if patch_file:
                    raise LoopError(reason)
                print(f"  Blocked: {reason}", flush=True)
                continue
            commit = git(candidate, "-c", "commit.gpgSign=false", "commit-tree", tree,
                         "-p", active["base"], "-m", f"Local build-loop checkpoint: {name}",
                         env={**os.environ, **CHECKPOINT_IDENTITY})
            active["checkpoint"] = commit
            active["tree"] = tree
            atomic_json(state_file, state)
            checkpoint(root, state, active, candidate)
            completed_this_run += 1
            if args.batch:
                return


def baseline_check(root, batch, args):
    import tempfile

    candidate = root / "candidate"
    with exclusive(root):
        state = read_json(root / "state.json")
        if state["active"] or head(candidate) != state["head"]:
            raise LoopError("Baseline checks require a clean checkpoint and no active batch")
        if git(candidate, "status", "--porcelain", "--untracked-files=all"):
            raise LoopError("Baseline check requires a clean candidate")
        evidence = root / "evidence"
        evidence.mkdir(exist_ok=True)
        log_dir = Path(tempfile.mkdtemp(prefix=f"baseline-{batch['id']}-", dir=evidence))
        print(f"Baseline {state['head']} · {log_dir}")
        reason = verify(candidate, batch, log_dir, args)
        if reason:
            raise LoopError(reason)
        print(f"Baseline component checks passed · {log_dir}")


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Enter a positive integer")
    return number


def parser():
    default_base = "61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf"
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", type=Path, default=PACKAGE / "run")
    p.add_argument("--queue", type=Path, default=PACKAGE / "queue.json")
    p.add_argument("--backlog", type=Path, default=PACKAGE / "TestLookup_Technical_and_Functional_Implementation_Backlog.md")
    p.add_argument("--python", default=sys.executable, help="Python interpreter for default verification")
    p.add_argument("--python-for", action="append", default=[], metavar="DIR=INTERPRETER")
    p.add_argument("--check-timeout", type=positive, default=600, metavar="SECONDS")
    actions = p.add_subparsers(dest="action", required=True)
    initialize_args = actions.add_parser("init", help="prepare a separate candidate at the exact baseline")
    initialize_args.add_argument("--source", type=Path, required=True)
    initialize_args.add_argument("--base", default=default_base)
    initialize_args.add_argument("--fetch-url", help="fetch the same pinned object over HTTPS if local Git transport is unavailable")
    actions.add_parser("plan", help="print what is ready, deferred or verified")
    check = actions.add_parser("check", help="run a fixed check on the current clean checkpoint")
    check.add_argument("--batch", required=True)
    run = actions.add_parser("run", help="edit and independently verify batches")
    run.add_argument("--codex", help="path to native Codex executable")
    run.add_argument("--patch", type=Path, help="apply a locally prepared Git patch for --batch and run its full fixed checks")
    run.add_argument("--batch", help="run only the named ready batch")
    run.add_argument("--limit", type=positive, help="stop after this many new local checkpoints")
    run.add_argument("--attempts", type=positive, default=2, help="attempts per batch")
    run.add_argument("--retry", action="store_true", help="grant more attempts to the exhausted active batch")
    run.add_argument("--agent-timeout", type=positive, default=1800, metavar="SECONDS")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        batch_map, stories = load_plan(args.queue, args.backlog)
        root = args.run_dir.expanduser().resolve()
        for action in args.python_for:
            directory, equal, interpreter = action.partition("=")
            if not directory or not equal or not interpreter:
                raise LoopError("--python-for expects DIR=INTERPRETER")
        args.python_by_dir = dict(action.split("=", 1) for action in args.python_for)
        if args.action == "init":
            initialize(root, args.source.expanduser().resolve(), args.base, args.fetch_url)
        elif args.action == "plan":
            state_file = root / "state.json"
            state = read_json(state_file) if state_file.is_file() else {"active": None, "completed": {}}
            print_plan(batch_map, state)
        elif args.action == "check":
            batch = batch_map.get(args.batch)
            if not batch or not batch["ready"]:
                raise LoopError("Specify a batch with configured checks")
            baseline_check(root, batch, args)
        else:
            if args.batch and args.batch not in batch_map:
                raise LoopError(f"Unknown batch: {args.batch}")
            run_loop(root, batch_map, stories, args)
    except KeyboardInterrupt:
        print("Interrupted. The next run resumes the recorded active batch.", file=sys.stderr)
        return 130
    except (LoopError, OSError, ValueError, KeyError) as exc:
        print(f"Blocked: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
