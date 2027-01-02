"""What ``testlookup cases import`` reads a file's own columns and words as (TM-1 I4).

``--map "Case name=Title"`` reads a column as a TestLookup one, ``--map
"Reviewer="`` leaves it out, ``--map-value "Priority:Must have=high"`` maps a
priority or a type. ``--mapping NAME`` starts from a mapping that the project
saved on the Test cases page; the options win over it. The server checks the
result, so a wrong name is its answer, not a second list kept here.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from testlookup_cli import client
from testlookup_cli.errors import EXIT_NOT_FOUND, EXIT_VALIDATION, CLIError

SAVED_VIEWS = "/api/v1/saved-views"
KIND = "case_import_mapping"
VALUE_COLUMNS = {"priority": "Priority", "type": "Type"}
NO_TITLE = "import_no_title_column"
#: Names printed in one message.
MAX_NAMES = 20


def _key(text: str) -> str:
    """A name as the server compares it: without regard to capitals and repeated spaces."""
    return " ".join(text.split()).lower()


def _put(found: dict[str, Any], name: str, value: Any) -> None:
    """Set ``name``, in place of the same name in other capitals."""
    for other in [one for one in found if _key(one) == _key(name)]:
        del found[other]
    found[name] = value


def parse(columns: Optional[list[str]], values: Optional[list[str]]) -> dict[str, dict[str, Any]]:
    """The mapping that ``--map`` and ``--map-value`` spell. The last ``=`` separates, so a column name may hold one."""
    mapping: dict[str, dict[str, Any]] = {"columns": {}, "values": {}}
    for given in columns or []:
        name, equals, to = given.rpartition("=")
        if not equals or not name.strip():
            raise CLIError(f"--map '{given}': write it as \"Column in the file=TestLookup column\".", EXIT_VALIDATION)
        _put(mapping["columns"], name.strip(), to.strip() or None)
    for given in values or []:
        left, equals, to = given.rpartition("=")
        column, colon, value = left.partition(":")
        name = VALUE_COLUMNS.get(_key(column))
        if not (equals and colon and name and value.strip() and to.strip()):
            raise CLIError(
                f"--map-value '{given}': write it as \"Priority:Value in the file=high\" or \"Type:Value in the file=e2e\".",
                EXIT_VALIDATION,
            )
        _put(mapping["values"].setdefault(name, {}), value.strip(), to.strip())
    return mapping


async def _saved(name: str, project_id: str, profile_name: Optional[str]) -> dict[str, Any]:
    """The project's saved mapping of this name, or the caller's own when two people used it."""
    params = {"project_id": project_id, "page": "test_management"}
    listed = await client.request("GET", SAVED_VIEWS, params=params, profile_name=profile_name)
    mappings = [one for one in listed or [] if (one.get("filters") or {}).get("kind") == KIND]
    found = [one for one in mappings if _key(str(one.get("name"))) == _key(name)]
    if not found:
        names = ", ".join(sorted(str(one.get("name")) for one in mappings)[:MAX_NAMES])
        raise CLIError(
            f"The project has no saved import mapping named '{name}'. "
            + (f"It has: {names}." if names else "Save one on the Test cases page, under Import."), EXIT_NOT_FOUND,
        )
    if len(found) > 1:
        me = await client.request("GET", "/api/v1/auth/me", profile_name=profile_name)
        found = [one for one in found if one.get("user_id") == (me or {}).get("id")]
        if len(found) != 1:
            raise CLIError(f"The project has more than one saved import mapping named '{name}'. Rename one of them.", EXIT_VALIDATION)
    return found[0]["filters"]


async def form_of(given: dict[str, dict[str, Any]], saved: Optional[str], *, project_id: str,
                  profile_name: Optional[str]) -> dict[str, str]:
    """The form fields to send with the file: the saved mapping with the options over it; none without either."""
    mapping: dict[str, dict[str, Any]] = {"columns": {}, "values": {}}
    if saved is not None:
        filters = await _saved(saved, project_id, profile_name)
        mapping = {"columns": dict(filters.get("columns") or {}),
                   "values": {column: dict(found) for column, found in (filters.get("values") or {}).items()}}
    for name, to in given["columns"].items():
        if to is not None:                      # the option takes the column over from the one that had it
            for other in [one for one, had in mapping["columns"].items() if had is not None and _key(had) == _key(to)]:
                del mapping["columns"][other]
        _put(mapping["columns"], name, to)
    for column, found in given["values"].items():
        for value, to in found.items():
            _put(mapping["values"].setdefault(column, {}), value, to)
    return {"mapping": json.dumps(mapping)} if mapping["columns"] or mapping["values"] else {}


def _listed(names: list[str]) -> str:
    more = len(names) - MAX_NAMES
    return ", ".join(names[:MAX_NAMES]) + (f" and {more} more" if more > 0 else "")


def missing_title(detail: Any) -> Optional[str]:
    """How to say which column is the title, for a refusal or a failed check that lists the file's columns."""
    report = detail.get("mapping_report") if isinstance(detail, dict) else None
    names = [str(one.get("name")) for one in (report or {}).get("columns") or [] if one.get("state") != "read"]
    if not names:
        return None
    return f"Its other columns: {_listed(names)}. Say which one is the title, for example --map \"{names[0]}=Title\"."


def read_under_another_name(report: dict) -> Optional[str]:
    """The columns that were read as a TestLookup column of another name, without anybody mapping them.

    Those of another tool's export: ``TestRail ID as External Ref``. A spreadsheet's columns are read by their own names."""
    columns = (report.get("mapping_report") or {}).get("columns") or []
    pairs = [
        f"{one['name']} as {one['reads_as']}" for one in columns
        if isinstance(one, dict) and one.get("state") == "read" and one.get("reads_as")
        and _key(str(one.get("name") or "")) != _key(str(one["reads_as"]))
    ]
    return f"Read: {_listed(pairs)}." if pairs else None


def whose_export(report: dict) -> Optional[str]:
    """The tool whose export the server took the file for: an ``.xml`` file and a workbook are told by what they hold."""
    tool = (report.get("mapping_report") or {}).get("tool")
    if not isinstance(tool, str) or not tool.strip():
        return None
    return f"The file is an export of {tool.strip()}: each of its cases is one row."


def read_as_another_word(report: dict) -> Optional[str]:
    """The priorities of another tool's export that were read as another word, without anybody mapping them.

    Zephyr Scale's ``Normal as medium``: a priority is one of four, so the tool's own word for one is said.
    A type is kept as the tool names it, and a spreadsheet's values are read by their own words."""
    mapping = report.get("mapping_report") or {}
    if not mapping.get("tool"):
        return None
    found = [
        one for one in mapping.get("values") or []
        if isinstance(one, dict) and one.get("column") == "Priority" and not one.get("mapped") and one.get("reads_as")
        and _key(str(one.get("value") or "")) != _key(str(one["reads_as"]))
    ]
    if not found:
        return None
    pairs = [f"{one['value']} as {one['reads_as']}" for one in found]
    return f"Read values: {_listed(pairs)}. --map-value \"Priority:{found[0]['value']}=...\" reads one as something else."


def unread_columns(report: dict) -> Optional[str]:
    """The file's columns that nothing was read from."""
    names = [str(one) for one in (report.get("headers") or {}).get("unknown") or []]
    if not names:
        return None
    what = "This column is" if len(names) == 1 else "These columns are"
    return f"{what} not imported: {_listed(names)}. --map \"{names[0]}=...\" imports one as a TestLookup column."
