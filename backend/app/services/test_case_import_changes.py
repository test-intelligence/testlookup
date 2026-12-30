"""What an import would change on the cases that are there, for the dry run to show (TM-1 I1).

* **A cell that reads as the export writes it is no edit.** :func:`edited` takes
  such cells out of a row before anything judges them, so a file that nobody
  edited changes nothing, whatever the cases hold (a tag with a comma, a type
  from before the rules).
* **Each change shows both sides**, in the shape ``GET /cases/{id}/diff``
  answers (:func:`field_changes`). A masked parameter's value is never in it. A
  long text is cut to the part around the first difference, and the whole answer
  has a limit (:class:`Allowance`): a row past it names its fields only.

Pure: nothing here reads or writes the database.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Mapping, Optional

from app.services.test_case_parameters import merge_masked_parameters
from app.services.test_case_version_diff import diff_versions

#: How much of each side of a long text is shown, and how much of what is the same comes before the difference.
SHOWN_CHARS = 500
_LEAD_CHARS = 60
#: What all rows of one answer show together.
ANSWER_CHARS = 2_000_000
_CUT = "…"


def _plain(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def edited(raw: Mapping[str, str], columns: set[str], exported: Mapping[str, str], *,
           originals: Optional[Mapping[str, str]] = None) -> tuple[dict[str, str], set[str]]:
    """Remove unchanged cells, accepting both the stored text and its escaped export.

    Comparing with the original cell identifies a prefix the writer actually
    added. A literal apostrophe, even one before ``=``, is part of the value.
    """
    originals = originals if originals is not None else exported
    same = {
        column for column, text in exported.items()
        # Some spreadsheet programs drop the writer-added prefix on saving.
        if _plain(raw.get(column, "")) in (_plain(text), _plain(originals.get(column, text)))
    }
    return {column: text for column, text in raw.items() if column not in same}, columns - same


def _cut(text: str, start: int) -> str:
    end = start + SHOWN_CHARS
    return (_CUT if start else "") + text[start:end] + (_CUT if len(text) > end else "")


def shortened(before: Any, after: Any) -> tuple[Any, Any]:
    """Both sides of a change, long texts cut to the same place: a little before the first difference."""
    texts = [side for side in (before, after) if isinstance(side, str)]
    if not any(len(text) > SHOWN_CHARS for text in texts):
        return before, after
    first = 0
    if len(texts) == 2:
        shorter = min(len(text) for text in texts)
        first = next((at for at in range(shorter) if texts[0][at] != texts[1][at]), shorter)
    start = max(0, first - _LEAD_CHARS)
    return tuple(_cut(side, start) if isinstance(side, str) else side for side in (before, after))  # type: ignore[return-value]


def _bounded(change: dict[str, Any]) -> dict[str, Any]:
    """The change with every pair of texts in it shortened."""
    if "before" in change or "after" in change:
        change["before"], change["after"] = shortened(change.get("before"), change.get("after"))
    for value in change.values():
        if isinstance(value, list) and all(isinstance(one, dict) for one in value):
            for one in value:
                _bounded(one)
    return change


def field_changes(
    stored: Any, changes: Mapping[str, Any], *, owner: Optional[str] = None, links: Any = None,
    folder: Optional[str] = None, field_names: Mapping[str, str], people: Mapping[str, str],
) -> list[dict[str, Any]]:
    """What ``changes`` does to the ``stored`` case: field, label and both sides, in the History tab's order.

    ``changes``: field -> new value, and also ``owner`` (a username, or nothing), ``requirement_links``,
    ``folder_path`` and ``status``. ``owner``, ``links`` and ``folder`` are what the case has now.
    """
    before = {**dict(vars(stored) if isinstance(stored, SimpleNamespace) else stored._mapping),
              "requirement_links": links or []}
    after = {**before, **{field: value for field, value in changes.items() if field not in ("owner", "folder_path")}}
    if "parameters" in changes:
        after["parameters"] = merge_masked_parameters(before["parameters"], changes["parameters"])
    if "custom_fields" in changes:
        after["custom_fields"] = {**(before["custom_fields"] or {}), **changes["custom_fields"]}
    found = diff_versions(
        SimpleNamespace(**before), SimpleNamespace(**after), field_names=field_names, people=people,
    )
    if "owner" in changes:
        found.append({"field": "owner", "label": "Owner", "before": owner, "after": changes["owner"]})
    if "folder_path" in changes:
        found.append({"field": "folder_path", "label": "Folder", "before": folder or None,
                      "after": changes["folder_path"] or None})
    return [_bounded(change) for change in found]


def _size(value: Any) -> int:
    if isinstance(value, dict):
        return sum(len(key) + _size(one) for key, one in value.items())
    if isinstance(value, list):
        return sum(_size(one) for one in value)
    return len(str(value))


class Allowance:
    """What is left of one answer's :data:`ANSWER_CHARS`."""

    def __init__(self, chars: int = ANSWER_CHARS) -> None:
        self.left = chars

    def take(self, changes: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
        """The changes, or ``None`` when they are more than what is left."""
        size = _size(changes)
        if size > self.left:
            return None
        self.left -= size
        return changes
