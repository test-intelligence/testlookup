"""Options every command declares the same way (issue 996).

One ``--output/-o`` with a fixed list of values, ``--json`` as its shortcut,
one ``--out-file`` for a file a command writes and one ``--profile``. The
older spellings still work, hidden from help: ``--format`` for the output
format, and ``-o <file>`` / ``--output <file>`` / ``--out <file>`` for a file.
Using one prints a single note on stderr, never on stdout.

Help also has one shape: ``examples()`` builds the ``Examples:`` block every
command carries in its epilog, and ``ENVIRONMENT_HELP`` is the section the
root help and ``auth --help`` end with.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Optional

import typer

#: The values of ``--output`` on every command.
FORMATS = ("table", "json", "yaml")
#: The values that print one document on stdout.
STRUCTURED = ("json", "yaml")

OUTPUT_HELP = "Output format."
JSON_HELP = "Shortcut for --output json."
PROFILE_HELP = "Saved profile to use. Default: TESTLOOKUP_PROFILE, else the active profile."
OUT_FILE_HELP = "Where to write the file."


class LegacyFile(str):
    """A ``-o`` / ``--output`` value that is not a format name, on a command where it used to name the file."""


def metavar(values: Iterable[str]) -> str:
    """``[a|b|c]``, the way help shows a fixed list of values."""
    return "[" + "|".join(values) + "]"


def choice(values: Iterable[str], *, canonical: bool = False) -> Callable[[str], str]:
    """A parser for an option that takes one of ``values``, in any letter case.

    The value comes back as typed, or as listed in ``values`` with ``canonical``.
    Anything else is a usage error (exit 2) that names the values.
    """
    listed = tuple(values)
    by_lower = {value.lower(): value for value in listed}

    def parse(value: str) -> str:
        text = str(value)
        if text.lower() in by_lower:
            return by_lower[text.lower()] if canonical else text
        raise typer.BadParameter(f"'{text}' is not one of {', '.join(listed)}.")

    return parse


def choice_option(default, *names: str, values: Iterable[str], help: str, canonical: bool = False):
    """An option with a fixed list of values: help shows ``[a|b|c]`` and anything else is refused."""
    listed = tuple(values)
    return typer.Option(
        default, *names, help=help, parser=choice(listed, canonical=canonical), metavar=metavar(listed),
        autocompletion=lambda: list(listed),
    )


def _format_parser(formats: tuple[str, ...], file_alias: bool) -> Callable[[str], str]:
    strict = choice(formats, canonical=True)

    def parse(value: str) -> str:
        if isinstance(value, LegacyFile):
            return value
        if file_alias and str(value).lower() not in formats:
            return LegacyFile(value)
        return strict(value)

    return parse


def output(
    *, formats: tuple[str, ...] = FORMATS, file_alias: bool = False, help: str = OUTPUT_HELP, default: str = "table",
):
    """``--output/-o``: the format of what the command prints.

    ``file_alias`` is for the commands where ``-o`` used to name the output
    file: a value that is not a format name is kept as a :class:`LegacyFile`
    for :func:`resolve_out_file`, so ``-o report.pdf`` still works. ``default``
    is ``table`` everywhere but on a command that has always printed JSON.
    """
    return typer.Option(
        default, "--output", "-o", help=help, parser=_format_parser(formats, file_alias),
        metavar=metavar(formats), autocompletion=lambda: list(formats),
    )


def json_flag():
    """``--json``: the shortcut for ``--output json``, on every command that has ``--output``."""
    return typer.Option(False, "--json", help=JSON_HELP)


def format_alias(*, formats: tuple[str, ...] = FORMATS):
    """``--format``: the old spelling of ``--output``. Hidden; using it prints one note."""
    return typer.Option(
        None, "--format", hidden=True, help="Deprecated: use --output.",
        parser=choice(formats, canonical=True), metavar=metavar(formats),
    )


def out_file(help: str = OUT_FILE_HELP):
    """``--out-file``: the file a command writes. One name on every command that writes one."""
    return typer.Option(None, "--out-file", help=help)


def out_alias():
    """``--out``: the old spelling of ``--out-file`` on ``reports pdf``. Hidden; using it prints one note."""
    return typer.Option(None, "--out", hidden=True, help="Deprecated: use --out-file.")


def profile(help: str = PROFILE_HELP):
    """``--profile``, with the same help on every command."""
    return typer.Option(None, "--profile", help=help)


def note(message: str) -> None:
    """One line on stderr for the person; stdout stays what a script reads."""
    typer.echo(f"Note: {message}", err=True)


def resolve_output(output_format: str, as_json: bool = False, legacy_format: Optional[str] = None) -> str:
    """The format to print in, from ``--output``, ``--json`` and the hidden ``--format``.

    ``--json`` wins, as it did on the commands that had both. ``--format``
    still selects the format and says, once, that ``--output`` replaces it.
    """
    if legacy_format is not None:
        note("--format is deprecated for the output format: use --output (-o).")
        output_format = legacy_format
    if as_json:
        return "json"
    return str(output_format)


def resolve_out_file(
    out_file: Optional[Path],
    output_format: str,
    as_json: bool = False,
    *,
    legacy_out: Optional[Path] = None,
    default: Optional[Path] = None,
    required: bool = True,
) -> tuple[Optional[Path], str]:
    """``(file, format)`` for a command that writes a file and prints what it wrote.

    The file comes from ``--out-file``. ``-o <file>`` / ``--output <file>``
    (and ``--out`` where it existed) still name it, with one note: on these
    commands ``-o`` now selects the output format, and only a value that is
    not ``table``, ``json`` or ``yaml`` is taken as the file.
    """
    legacy: Optional[Path] = None
    if isinstance(output_format, LegacyFile):
        note(
            f"-o/--output {output_format} was taken as the file to write. That use is deprecated: -o now "
            "selects the output format (table, json, yaml). Name the file with --out-file."
        )
        legacy, output_format = Path(output_format), "table"
    if legacy_out is not None:
        note("--out is deprecated: use --out-file.")
        legacy = legacy if legacy is not None else Path(legacy_out)
    if out_file is not None and legacy is not None and Path(out_file) != legacy:
        raise typer.BadParameter(
            f"the file is named twice ({out_file} and {legacy}). Give it once, with --out-file.",
            param_hint="'--out-file'",
        )
    chosen = out_file if out_file is not None else legacy if legacy is not None else default
    if chosen is None and required:
        raise typer.BadParameter("say where to write the file.", param_hint="'--out-file'")
    return (Path(chosen) if chosen is not None else None), resolve_output(output_format, as_json)


# ── help ─────────────────────────────────────────────────────────────────


def examples(*commands: str) -> str:
    """The ``Examples:`` block of a command's help (its epilog).

    Each command is its own paragraph, so every Typer release keeps one per
    line. ``cli/tests/test_help_conventions.py`` parses each one against the
    command, so an example cannot name an option that does not exist.
    """
    return "Examples:\n\n" + "\n\n".join(commands)


#: ``(variable, what it is, the other name that is also read)``. The first name wins when both are set.
ENVIRONMENT = (
    ("TESTLOOKUP_URL", "The server address, for example https://testlookup.example.com.", "TESTLOOKUP_ENDPOINT"),
    (
        "TESTLOOKUP_API_KEY", "An API key (web app: Admin > Account > My API keys).",
        "TESTLOOKUP_TOKEN (an API key, or a login token)",
    ),
    ("TESTLOOKUP_PROFILE", "The saved profile to use. A saved profile wins over the two variables above.", ""),
    ("TESTLOOKUP_PROJECT", "The default for --project: a project id or name.", ""),
    (
        "TESTLOOKUP_BUILD",
        "The default for --build on upload (TESTLOOKUP_BRANCH and TESTLOOKUP_COMMIT for --branch and --commit). "
        "Without them upload reads the CI system's variables, then git.",
        "",
    ),
    ("TESTLOOKUP_WEB_URL", "The web app address, when it differs from the server address (for the links upload prints).", ""),
)


def _environment_help() -> str:
    lines = ["Environment:"]
    for name, text, also in ENVIRONMENT:
        lines.append(f"{name}: {text}" + (f" Also accepted: {also}." if also else ""))
    lines.append("Set up once with 'testlookup init'; see what is in use with 'testlookup doctor'.")
    return "\n\n".join(lines)


#: The section the root help and ``auth --help`` end with.
ENVIRONMENT_HELP = _environment_help()
