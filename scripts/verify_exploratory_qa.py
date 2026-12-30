#!/usr/bin/env python3
"""Repeat the December 29 defect regressions, preserving results and stopping on failure.

This validates a candidate; it never changes source, deploys, or retries a failed
step. Fix a reported failure, review the diff, then start a new invocation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND_TESTS = [
    "tests/test_test_plan_date_validation.py", "tests/test_test_plan_status_update.py",
    "tests/test_qa_empty_intelligence_review.py",
    "tests/regression/test_exploratory_qa_analytics_windows.py",
    "tests/regression/test_summary_report_flaky_and_effective_suite.py",
    "tests/regression/test_summary_report_release_scope.py",
    "tests/test_summary_report_service.py", "tests/test_summary_report_router.py",
    "tests/services/test_flaky_coach_and_quarantine_rows.py",
]
FRONTEND_TESTS = [
    "src/pages/CanonicalDetailPage.test.tsx", "src/pages/test-management/CaseEditForm.test.tsx",
    "src/pages/test-management/CaseEditForm.fields.test.tsx",
    "src/pages/test-management/caseEditModel.test.ts", "src/pages/TestManagementPage.plans.test.tsx",
    "src/pages/test-management/AuditTab.test.tsx", "src/pages/test-management/AuditTab.reading.test.tsx",
    "src/pages/OverviewPage.test.tsx", "src/pages/CoveragePage.test.tsx",
    "src/pages/FlakyTestsPage.test.tsx", "src/pages/SummaryReportPage.test.tsx",
    "src/pages/SummaryReportPage.flakyCriteria.test.ts",
    "src/pages/ReviewsPage.test.tsx", "src/pages/OnboardingPage.test.tsx",
    "src/pages/OnboardingPage.roles.test.tsx", "src/pages/ProjectMembersTab.test.tsx",
    "src/pages/ProjectMembersTab.scope.test.tsx", "src/pages/ProjectMembersTab.members.test.tsx",
    "src/pages/ProjectMembersTab.extraRoles.test.tsx", "src/pages/AgentStatusPage.test.tsx",
    "src/pages/AgentStatusPage.markdown.test.tsx", "src/pages/settings/MyNotificationsPage.test.tsx",
    "src/pages/settings/MyNotificationsPage.changes.test.tsx", "src/pages/settings/RetentionPage.test.tsx",
    "src/components/workflow/WorkflowTimeline.test.tsx", "src/components/workflow/WorkflowTimeline.events.test.tsx",
    "src/components/workflow/workflowPresets.test.ts", "src/components/ui/inPage/MasterDetail.test.tsx",
    "src/components/ui/inPage/DetailPane.test.tsx", "src/components/ui/Tabs.test.tsx",
    "src/components/layout/AppLayout.desktop.test.tsx",
    "src/utils/formatRetentionCutoff.test.ts", "src/utils/emptyWindow.test.ts",
]
BROWSER_TESTS = [
    "exploratory-test-management.spec.ts", "qa-mobile-failure-detail.spec.ts", "in-page-runs.spec.ts",
    "getting-started-journey.spec.ts", "fold-coverage.spec.ts", "fold-flaky.spec.ts",
]
NOTIFICATION_BROWSER_SPEC = "settings-notifications.spec.ts"
NOTIFICATION_BROWSER_CASE = r"(?:^|\s)/settings/my-notifications holds the personal preferences, two columns, and asks for nothing of the server$"
FOLD_BROWSER_SPEC = "fold-budget.spec.ts"
FOLD_BROWSER_CASES = (
    r"(?:^|\s)(?:/coverage: the primary content within 320 px, the page within 1400 px, nothing wider than its box"
    r"|/flaky: the primary content within 320 px, the page within 900 px, nothing wider than its box"
    r"|/(?:coverage|flaky): nothing wider than its box at 1280 px)$"
)


def fingerprint() -> str:
    """Include new source/tests too; ignored runtime outputs never enter this hash."""
    candidate = hashlib.sha256(subprocess.check_output(["git", "diff", "HEAD", "--binary"], cwd=ROOT))
    candidate.update(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT))
    names = subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=ROOT).decode().split("\0")
    for name in sorted(filter(None, names)):
        candidate.update(name.encode())
        candidate.update((ROOT / name).read_bytes())
    return candidate.hexdigest()


def process_options() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def stop_owned(process: subprocess.Popen) -> None:
    """Stop only the process tree created by this invocation, including test workers."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        stopped = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if stopped.returncode and process.poll() is None:
            process.kill()
    else:
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--browser", action="store_true", help="Include the synthetic browser journeys")
    parser.add_argument("--browser-channel", default=None, help="For example chrome; default is Playwright Chromium")
    parser.add_argument("--base-url", help="Use an already-running local candidate server instead of starting Vite")
    parser.add_argument("--build", action="store_true", help="Also build the production frontend after regression passes")
    args = parser.parse_args()
    node = shutil.which("node")
    if not node:
        parser.error("Node is required")
    if args.base_url and not args.browser:
        parser.error("--base-url requires --browser")
    # Browser fixtures are only intended for the local candidate, never a shared deployment.
    if args.base_url:
        from urllib.parse import urlparse
        if urlparse(args.base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
            parser.error("--base-url must name a loopback host")
    required = [ROOT / "backend" / path for path in BACKEND_TESTS]
    required += [FRONTEND / path for path in FRONTEND_TESTS]
    if args.browser:
        required += [FRONTEND / "tests/ci-e2e" / path for path in BROWSER_TESTS]
        required.append(FRONTEND / "tests/ci-e2e" / NOTIFICATION_BROWSER_SPEC)
        required.append(FRONTEND / "tests/ci-e2e" / FOLD_BROWSER_SPEC)
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    if missing:
        parser.error("Missing regression files: " + ", ".join(missing))
    manifest = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))
    installed_versions = {}
    for name in sorted(set(manifest.get("dependencies", {})) | set(manifest.get("devDependencies", {}))):
        package_file = FRONTEND / "node_modules" / name / "package.json"
        if not package_file.is_file():
            parser.error(f"Missing frontend dependency {name}; install the locked runtime first")
        installed = json.loads(package_file.read_text(encoding="utf-8"))["version"]
        expected = lock["packages"].get(f"node_modules/{name}", {}).get("version")
        if expected and installed != expected:
            parser.error(f"Frontend dependency {name} is {installed}, lockfile requires {expected}")
        installed_versions[name] = installed
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    out = ROOT / ".qa-validation" / stamp
    out.mkdir(parents=True)
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    if args.browser_channel:
        env["PLAYWRIGHT_CHANNEL"] = args.browser_channel
    env["PLAYWRIGHT_BASE_URL"] = args.base_url or "http://127.0.0.1:4185"
    diff = subprocess.check_output(["git", "diff", "HEAD", "--binary"], cwd=ROOT)
    candidate = fingerprint()
    result = {
        "base_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "tracked_diff_sha256": hashlib.sha256(diff).hexdigest(),
        "candidate_changes_sha256": candidate,
        "scope": "application regressions; website and full release gates are separate",
        "frontend_installed_versions": installed_versions,
        "python_version": sys.version,
        "browser_base_url": env["PLAYWRIGHT_BASE_URL"] if args.browser else None,
        "browser_channel": args.browser_channel or "chromium",
        "browser_server": "external-runtime-identity-unverified" if args.base_url else "owned-fresh-build" if args.browser else "not-requested",
        "started_at": stamp, "browser_requested": args.browser, "steps": [], "status": "running",
    }
    server = None
    server_log = None

    def save() -> None:
        (out / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    def run(name: str, command: list[str], cwd: Path, timeout: int = 600) -> None:
        if fingerprint() != candidate:
            raise RuntimeError("Candidate changed during validation; start a new invocation after edits are complete")
        print(f"Running {name}", flush=True)
        start = time.monotonic()
        log = out / f"{name}.log"
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, **process_options())
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                stop_owned(process)
                code = 124
                stream.write("\nTimed out; this step is not a pass.\n")
            except BaseException:
                stop_owned(process)
                raise
            if fingerprint() != candidate:
                code = 125
                stream.write("\nCandidate changed during this step; evidence invalidated.\n")
        result["steps"].append({"name": name, "exit_code": code, "seconds": round(time.monotonic() - start, 2), "log": log.name})
        save()
        print(f"{'PASS' if code == 0 else 'FAIL'} {name}: {log}", flush=True)
        if code:
            raise RuntimeError(f"{name} failed ({code}); inspect its first-attempt log before rerunning")

    try:
        if args.browser and not args.base_url:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", 4185)) == 0:
                    raise RuntimeError("Port 4185 is in use; use --base-url for a verified local candidate or stop its owner")
            run("browser-build-types", [node, "node_modules/@typescript/native/bin/tsc", "-p", "tsconfig.build.json"], FRONTEND)
            run("browser-build", [node, "node_modules/vite/bin/vite.js", "build"], FRONTEND)
            server_log = (out / "vite.log").open("w", encoding="utf-8")
            server = subprocess.Popen([node, "node_modules/vite/bin/vite.js", "preview", "--host", "127.0.0.1", "--port", "4185", "--strictPort"], cwd=FRONTEND, stdout=server_log, stderr=subprocess.STDOUT, **process_options())
            ready = False
            for _ in range(60):
                if server.poll() is not None:
                    break
                try:
                    with urlopen(env["PLAYWRIGHT_BASE_URL"] + "/login", timeout=1) as response:
                        ready = response.status == 200
                except OSError:
                    # Preview may not be listening yet; retry only within this
                    # bounded readiness window, then report a startup failure.
                    pass
                if ready:
                    break
                time.sleep(0.5)
            if not ready:
                raise RuntimeError("The isolated candidate server did not become ready; inspect vite.log")
        run("type-check", [node, "node_modules/@typescript/native/bin/tsc", "--noEmit"], FRONTEND)
        for iteration in range(1, args.iterations + 1):
            run(f"{iteration}-backend", [sys.executable, "-m", "pytest", "-p", "pytest_asyncio.plugin", *BACKEND_TESTS, "-q", "--tb=short", f"--junitxml={out / f'{iteration}-backend.xml'}"], ROOT / "backend")
            run(f"{iteration}-frontend", [node, "node_modules/vitest/vitest.mjs", "run", *FRONTEND_TESTS, "--maxWorkers=2", "--reporter=default", "--reporter=junit", f"--outputFile.junit={out / f'{iteration}-frontend.xml'}"], FRONTEND)
            if args.browser:
                run(f"{iteration}-browser", [node, "node_modules/@playwright/test/cli.js", "test", "--config", "playwright.exploratory.config.ts", "--output", str(out / f"{iteration}-browser-artifacts"), *BROWSER_TESTS], FRONTEND, 240)
                # The file's SMTP inventory explicitly requires dev StrictMode.
                # This personal-preferences case has the same inventory in preview.
                run(f"{iteration}-notifications-browser", [node, "node_modules/@playwright/test/cli.js", "test", "--config", "playwright.exploratory.config.ts", "--output", str(out / f"{iteration}-notifications-browser-artifacts"), NOTIFICATION_BROWSER_SPEC, "--grep", NOTIFICATION_BROWSER_CASE], FRONTEND, 240)
                # Keep the two changed pages' unchanged height/overflow budgets
                # without collecting every route in the general fold suite.
                run(f"{iteration}-fold-browser", [node, "node_modules/@playwright/test/cli.js", "test", "--config", "playwright.exploratory.config.ts", "--output", str(out / f"{iteration}-fold-browser-artifacts"), FOLD_BROWSER_SPEC, "--grep", FOLD_BROWSER_CASES], FRONTEND, 240)
        if args.build:
            run("build-types", [node, "node_modules/@typescript/native/bin/tsc", "-p", "tsconfig.build.json"], FRONTEND)
            run("build", [node, "node_modules/vite/bin/vite.js", "build"], FRONTEND)
            run("licenses", [node, "scripts/generate-third-party-licenses.mjs"], FRONTEND)
            run("bundle-budget", [node, "scripts/check-bundle-budget.mjs"], FRONTEND)
            run("theme", [node, "scripts/check-theme-tokens.mjs"], FRONTEND)
        result["status"] = "passed"
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        result["status"] = "failed"
        result["error"] = str(error)
        print(error, file=sys.stderr, flush=True)
    finally:
        try:
            if server is not None:
                stop_owned(server)
        except (OSError, subprocess.TimeoutExpired) as error:
            result["status"] = "failed"
            result["cleanup_error"] = str(error)
        finally:
            if server_log is not None:
                server_log.close()
            save()
            print(f"Results: {out / 'results.json'}", flush=True)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
