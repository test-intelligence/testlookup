"""What ``upload file`` and ``upload dir`` print for a person and for a CI log (issue 985).

Kept apart from ``commands/upload.py`` (the requests, the retries, the wait):
this module only words an outcome. Nothing here makes a request.
"""
from __future__ import annotations

import io
import os
import sys
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional
from urllib.parse import quote, urlsplit

from rich import box
from rich.console import Console
from rich.table import Table

from testlookup_cli import output

#: The address people open TestLookup at in a browser (the MCP server reads the
#: same variable). The API never returns one, and the API URL is not always the
#: web app's, so a run's address is printed only when this is set.
WEB_URL_ENV = "TESTLOOKUP_WEB_URL"

#: The order the counts are said in; a count of zero is left out.
_COUNTED = ("passed", "failed", "broken", "skipped", "unknown")

QUEUED_NOTICE = (
    "Queued, not yet read: the server accepted {what} and reads {it} in the background. "
    "This command exits 0 even if the server later refuses a file. "
    "Add --wait to fail the job on a bad file."
)


def tests_sentence(result: Any) -> str:
    """``3 tests: 2 passed, 1 failed`` from an upload status ``result``; ``""`` when it has no total."""
    if not isinstance(result, dict) or type(result.get("total")) is not int:
        return ""
    total = result["total"]
    said = f"{total} test" if total == 1 else f"{total} tests"
    counts = [f"{result[name]} {name}" for name in _COUNTED if type(result.get(name)) is int and result[name] > 0]
    if counts:
        said += ": " + ", ".join(counts)
    rejected = result.get("rejected")
    if type(rejected) is int and rejected > 0:
        said += f" ({rejected} more rejected by the server)"
    changed = result.get("names_changed")
    if type(changed) is int and changed > 0:
        held = "1 name" if changed == 1 else f"{changed} names"
        said += f"; {held} stored with [REDACTED] in place of what looks like a credential"
    return said


def web_address() -> str:
    """``TESTLOOKUP_WEB_URL`` without a trailing slash; ``""`` when unset or not one http(s) address."""
    address = (os.environ.get(WEB_URL_ENV) or "").strip().rstrip("/")
    try:
        parts = urlsplit(address)
    except ValueError:
        return ""
    usable = parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and not any(
        mark in address for mark in "@?#, "
    )
    return address if usable else ""


def run_url(run_id: Any) -> Optional[str]:
    """The run's page in the web app, or ``None`` when no web address is configured."""
    base = web_address()
    if not base or not isinstance(run_id, str) or not run_id.strip():
        return None
    return f"{base}/runs/{quote(run_id.strip(), safe='')}"


def with_run_url(data: dict) -> dict:
    """``data`` plus ``run_url`` when the run's address can be derived; otherwise ``data`` unchanged."""
    address = run_url(data.get("run_id"))
    return {**data, "run_url": address} if address else data


def next_step(run_id: Any) -> str:
    """Where to look next: the run's web address, else the command that shows the run."""
    address = run_url(run_id)
    if address:
        return f"Open the run: {address}"
    if isinstance(run_id, str) and run_id.strip():
        return f"Next: testlookup runs get {run_id.strip()}"
    return ""


def queued_notice(what: str, *, several: bool = False) -> str:
    return QUEUED_NOTICE.format(what=what, it="them" if several else "it")


def note(message: str, *, err: bool = False) -> None:
    """One plain line (no glyph, never parsed as markup) on stdout, or on stderr."""
    target = output.error_console if err else output.console
    target.print(output.plain(message), markup=False, highlight=False, emoji=False)


def file_fields(data: dict) -> dict:
    """One upload as rows for the key-value table: the counts as a sentence, never a dict."""
    shown = {key: value for key, value in data.items() if key not in ("result", "error")}
    if tests_sentence(data.get("result")):
        shown.pop("total_results", None)  # "0" until parsed; the closing sentence has the real count
    error = data.get("error")
    if isinstance(error, dict) and (error.get("message") or error.get("code")):
        shown["error"] = ": ".join(str(part) for part in (error.get("code"), error.get("message")) if part)
    return shown


#: The width the ``upload dir`` table is drawn at when stdout is not a terminal.
_LOG_TABLE_WIDTH = 120


def print_dir_table(rows: list[dict]) -> None:
    """``upload dir`` in table mode: file, run id, status, tests.

    Its own table, not ``output.print_table``: a run id is pasted into the
    next command, so that column is never shortened; a long file name folds.
    A CI log or a pipe has no width and Rich assumes 80 columns, which leaves
    the file name a dozen; there the table is drawn 120 wide instead.
    """
    console = output.console
    clean = output.encodable(sys.stdout)
    table = Table(show_lines=False, pad_edge=False, box=box.ASCII if console.options.ascii_only else box.HEAVY_HEAD)
    table.add_column("File", style="cyan", overflow="fold")
    table.add_column("Run Id", no_wrap=True, min_width=36)
    table.add_column("Status", no_wrap=True)
    table.add_column("Tests", overflow="fold")
    for row in rows:
        table.add_row(*[
            console.render_str(clean(str(row[key])), markup=False, emoji=False, highlight=False)
            for key in ("file", "run_id", "status", "tests")
        ])
    if console.is_terminal or console.width >= _LOG_TABLE_WIDTH:
        console.print(table)
        return
    drawn = io.StringIO()
    Console(file=drawn, width=_LOG_TABLE_WIDTH, color_system=None).print(table)
    console.print(drawn.getvalue().rstrip("\n"), markup=False, highlight=False, emoji=False, soft_wrap=True)


def dir_row(name: str, data: Optional[dict], *, waited: bool) -> dict:
    """One file of ``upload dir`` as a table row; ``data`` is ``None`` for a file the server never accepted."""
    if data is None:
        return {"file": name, "run_id": "—", "status": "not uploaded", "tests": "—"}
    state = data.get("state") or "queued"
    sentence = tests_sentence(data.get("result"))
    if not sentence:
        sentence = "—" if waited or state == "failed" else "not read yet"
    return {"file": name, "run_id": data.get("run_id") or "—", "status": state, "tests": sentence}


def _stderr_is_terminal() -> bool:
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


@contextmanager
def wait_progress(name: str) -> Iterator[Callable[[str, float], None]]:
    """A reporter the wait loop calls after each poll; it prints nothing when stderr is not a terminal.

    On a terminal one line is rewritten in place (``r.xml: parsing, 12s``) and
    cleared at the end. A CI log gets nothing from here: it cannot rewrite a
    line, and one line per poll would be 300 lines for a ten-minute wait.
    """
    if not _stderr_is_terminal():
        yield lambda _state, _elapsed: None
        return
    clean = output.encodable(sys.stderr)

    def report(state: str, elapsed: float) -> None:
        sys.stderr.write(f"\r\x1b[2K{clean(name)}: {clean(state)}, {elapsed:.0f}s")
        sys.stderr.flush()

    try:
        yield report
    finally:
        sys.stderr.write("\r\x1b[2K")
        sys.stderr.flush()
