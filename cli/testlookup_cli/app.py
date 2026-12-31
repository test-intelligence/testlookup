"""TestLookup CLI — root application and command registration."""
import sys

import typer

from testlookup_cli import __version__, options
from testlookup_cli.commands.analytics import analytics_app
from testlookup_cli.commands.audit import audit_app
from testlookup_cli.commands.auth import auth_app
from testlookup_cli.commands.doctor import doctor_app
from testlookup_cli.commands.health import health_app
from testlookup_cli.commands.init import INIT_EXAMPLES, init
from testlookup_cli.commands.projects import projects_app
from testlookup_cli.commands.runs import runs_app
from testlookup_cli.commands.tests import tests_app
from testlookup_cli.commands.search import search_app
from testlookup_cli.commands.intelligence import intelligence_app
from testlookup_cli.commands.deep import deep_app
from testlookup_cli.commands.reports import reports_app
from testlookup_cli.commands.reviews import reviews_app
from testlookup_cli.commands.keys import keys_app
from testlookup_cli.commands.upload import upload_app
from testlookup_cli.commands.ci_verdict import ci_verdict
from testlookup_cli.commands.ai_history import AI_HISTORY_EXAMPLES, COMPARE_AI_EXAMPLES, ai_history, compare_ai
from testlookup_cli.commands.compliance_pack import compliance_pack_app
from testlookup_cli.commands.release import release_app
from testlookup_cli.commands.activity import activity_app
from testlookup_cli.commands.case_writes import cases_app  # the group of cases.py with its writing commands
from testlookup_cli.commands.plans import plans_app
from testlookup_cli.commands.plan_runs import results_app
from testlookup_cli.commands.parity import defects_app, investigations_app, quarantine_app

app = typer.Typer(
    name="testlookup",
    help="TestLookup CLI — QA intelligence from your terminal",
    no_args_is_help=True,
    epilog=options.ENVIRONMENT_HELP,
)


# ANSI escapes that mirror the GUI's bracketed wordmark exactly:
# blue brackets (#4493f8 ≈ 256-color slot 75), bold "testlookup", dim suffix.
# Auto-disabled when stdout is not a TTY (piping to a file, CI logs without
# colour, etc.) so test output stays clean.
def _banner_for_version() -> str:
    if sys.stdout.isatty():
        BLUE = "\033[38;5;75m"
        BOLD = "\033[1m"
        DIM = "\033[2m"
        RESET = "\033[0m"
        return f"{BLUE}[{RESET}{BOLD}testlookup{RESET}{BLUE}]{RESET} {DIM}v{__version__} · local-first{RESET}"
    return f"[testlookup] v{__version__} · local-first"


def version_callback(value: bool):
    if value:
        typer.echo(_banner_for_version())
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(None, "--version", "-V", callback=version_callback, is_eager=True, help="Show version"),
):
    """TestLookup CLI — inspect runs, tests, intelligence, and reports from your terminal."""


# Issue 987: the first command a new user runs.
app.command("init", epilog=INIT_EXAMPLES)(init)

# Register command groups
app.add_typer(auth_app, name="auth")
app.add_typer(doctor_app, name="doctor")
app.add_typer(health_app, name="health")
app.add_typer(projects_app, name="projects")
app.add_typer(runs_app, name="runs")
app.add_typer(tests_app, name="tests")
app.add_typer(search_app, name="search")
app.add_typer(intelligence_app, name="intelligence")
app.add_typer(deep_app, name="deep")
app.add_typer(reports_app, name="reports")
app.add_typer(reviews_app, name="reviews")
app.add_typer(analytics_app, name="analytics")
app.add_typer(keys_app, name="keys")
app.add_typer(upload_app, name="upload")
# W11 REL-11: verify a downloaded compliance pack offline (no request).
app.add_typer(compliance_pack_app, name="compliance-pack")
# TM-4 A4: the audit records against their signed checkpoints, and an exported audit trail offline.
app.add_typer(audit_app, name="audit")
# W18 DEV-01: the release gate as a CI exit code, and parity with the MCP tools.
app.add_typer(release_app, name="release")
app.add_typer(quarantine_app, name="quarantine")
app.add_typer(defects_app, name="defects")
app.add_typer(investigations_app, name="investigations")
# W18 DEV-04: the project activity ledger.
app.add_typer(activity_app, name="activity")
# W34 STRAT-11: authored test cases (`tests` is a run's results). TM-8 W1: create, update and import too.
app.add_typer(cases_app, name="cases")
# TM-2 E3: a plan's results as data. TM-8 W1: `plans run create` and `results record`.
app.add_typer(plans_app, name="plans")
app.add_typer(results_app, name="results")

# Single top-level command (not a group): `testlookup ci-verdict <id>` (or `--run <id>`).
# US-5.2 — exits 0 when the only failures in a run are quarantined tests.
app.command("ci-verdict", epilog=options.examples(
    "testlookup ci-verdict <run-id>",
    "testlookup ci-verdict <run-id> -p Payments --timeout-seconds 300 -o json",
    "testlookup ci-verdict --run <run-id> --strict",
))(ci_verdict)

# AIH-07: the stored versions of a run's AI analysis, and what changed in it
# since the previous run. ``intelligence history`` is the same command under
# its older name, kept working and left out of help (issue 991).
app.command("ai-history", epilog=AI_HISTORY_EXAMPLES)(ai_history)
app.command("compare-ai", epilog=COMPARE_AI_EXAMPLES)(compare_ai)


if __name__ == "__main__":
    app()
