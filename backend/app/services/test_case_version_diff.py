"""What changed between two saved versions of a test case (TM-3 V6). Pure: no session, no I/O.

The History tab compares the versions it holds with
``frontend/src/pages/test-management/caseHistoryModel.ts``. This module answers
the same question for the API, with the same rules:

* steps are compared by position (added, removed, the action or the expected
  result changed);
* a parameter is compared by name. The stored rows hold the real value of a
  masked parameter (it is masked when it is read), so the comparison sees that
  it changed and the answer says ``masked``, never the value;
* a fact a version did not record (its owner before 0222, its requirement links
  before 0285) is not compared, so "not recorded" never reads as a change.

``frontend/src/pages/test-management/__fixtures__/caseVersionDiffs.json`` holds
cases both sides are tested on, so the two cannot drift apart.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from app.services.shared_step_vocab import links_in
from app.services.test_case_parameters import is_masked_parameter

#: The compared fields and their labels, in the History tab's reading order.
DIFF_FIELDS: tuple[tuple[str, str], ...] = (
    ("title", "Title"), ("status", "Status"), ("assignee_id", "Owner"), ("description", "Description"),
    ("objective", "Objective"), ("preconditions", "Preconditions"), ("steps", "Steps"),
    ("expected_result", "Expected result"), ("parameters", "Parameters"), ("test_data", "Test data"),
    ("requirement_links", "Requirements"),
    ("test_type", "Test type"), ("priority", "Priority"), ("severity", "Severity"),
    ("feature_area", "Feature area"), ("suite_name", "Suite"), ("tags", "Tags"),
    ("estimated_duration_minutes", "Estimated duration"), ("is_automated", "Automated"),
    ("automation_status", "Automation status"), ("custom_fields", "Custom fields"),
    ("file_ids", "Files"), ("external_ref", "External ref"),
)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _dicts(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def diff_steps(before: Any, after: Any) -> list[dict[str, Any]]:
    """``[{position, kind: added | removed | changed, part: action | expected_result | None, before, after}]``."""
    old, new = _dicts(before), _dicts(after)
    changes: list[dict[str, Any]] = []
    for index in range(max(len(old), len(new))):
        position = index + 1
        if index >= len(old):
            changes.append({"position": position, "kind": "added", "part": None,
                            "before": None, "after": _text(new[index].get("action"))})
        elif index >= len(new):
            changes.append({"position": position, "kind": "removed", "part": None,
                            "before": _text(old[index].get("action")), "after": None})
        else:
            for part in ("action", "expected_result"):
                was, now = _text(old[index].get(part)), _text(new[index].get(part))
                if was != now:
                    changes.append({"position": position, "kind": "changed", "part": part,
                                    "before": was, "after": now})
    return changes


def diff_shared_steps(before: Any, after: Any, *, names: Mapping[str, str]) -> list[dict[str, Any]]:
    """``[{name, before, after}]``: the shared steps that came, went or are at another version, by name.

    ``names``: a block's id -> its name. A block used at two versions at once counts at its highest.
    """
    def used(steps: Any) -> dict[str, int]:
        highest: dict[str, int] = {}
        for link in links_in([steps]):
            highest[link.block_id] = max(link.version, highest.get(link.block_id, 0))
        return highest

    old, new = used(before), used(after)
    changed = [block_id for block_id in {*old, *new} if old.get(block_id) != new.get(block_id)]
    return sorted(
        ({"name": names.get(block_id, "Shared steps"), "before": old.get(block_id), "after": new.get(block_id)}
         for block_id in changed),
        key=lambda one: str(one["name"]).lower(),
    )


def diff_files(before: Any, after: Any, *, names: Mapping[str, str]) -> list[dict[str, Any]]:
    """``[{file_name, kind: added | removed}]``; ``names``: a file's id -> its name."""
    old, new = ([str(item) for item in side] if isinstance(side, list) else [] for side in (before, after))
    return [
        {"file_name": names.get(file_id, "File"), "kind": kind}
        for kind, ids, others in (("removed", old, new), ("added", new, old))
        for file_id in ids if file_id not in others
    ]


def diff_parameters(before: Any, after: Any) -> list[dict[str, Any]]:
    """``[{name, kind: added | removed | changed | masked, before, after}]``; a masked value is never carried."""
    old = {_text(row.get("name")): row for row in _dicts(before)}
    new = {_text(row.get("name")): row for row in _dicts(after)}
    changes: list[dict[str, Any]] = []

    def add(name: str, kind: str, was: Optional[str] = None, now: Optional[str] = None) -> None:
        changes.append({"name": name, "kind": kind, "before": was, "after": now})

    for name in [*old, *(name for name in new if name not in old)]:
        was, now = old.get(name), new.get(name)
        if now is None:
            add(name, "removed")
        elif was is None:
            if is_masked_parameter(now):
                add(name, "masked")
            else:
                add(name, "added", now=_text(now.get("value")))
        elif is_masked_parameter(was) != is_masked_parameter(now):
            add(name, "masked")
        elif _text(was.get("value")) != _text(now.get("value")):
            if is_masked_parameter(now):
                add(name, "masked")
            else:
                add(name, "changed", _text(was.get("value")), _text(now.get("value")))
    return changes


def diff_requirement_links(before: Any, after: Any) -> list[dict[str, Any]]:
    """``[{requirement_key, kind: added | removed | changed, before, after}]`` (the link types), by normalised key."""
    old = {_text(row.get("requirement_key_norm") or row.get("requirement_key")): row for row in _dicts(before)}
    new = {_text(row.get("requirement_key_norm") or row.get("requirement_key")): row for row in _dicts(after)}
    changes: list[dict[str, Any]] = []
    for norm in [*old, *(norm for norm in new if norm not in old)]:
        was, now = old.get(norm), new.get(norm)
        kind = "added" if was is None else "removed" if now is None else "changed"
        if was is not None and now is not None and was.get("link_type") == now.get("link_type"):
            continue
        changes.append({
            "requirement_key": _text((now or was or {}).get("requirement_key")), "kind": kind,
            "before": was.get("link_type") if was else None, "after": now.get("link_type") if now else None,
        })
    return changes


def diff_custom_fields(
    before: Any, after: Any, *, names: Mapping[str, str], people: Mapping[str, str],
) -> list[dict[str, Any]]:
    """``[{key, name, before, after}]`` by field, as text; ``names``: key -> the field's name.

    ``people``: a user id -> that person's name. The fields come in the order
    of ``names``, the project's own.
    """
    old, new = before if isinstance(before, dict) else {}, after if isinstance(after, dict) else {}

    def shown(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, list):
            return ", ".join(str(item) for item in value)
        return people.get(str(value), str(value))

    ordered = [key for key in names if key in old or key in new]
    ordered += sorted({*old, *new} - set(ordered))
    return [
        {"key": key, "name": names.get(key, key), "before": shown(old.get(key)), "after": shown(new.get(key))}
        for key in ordered if old.get(key) != new.get(key)
    ]


def _plain(field: str, value: Any) -> Any:
    if field == "tags":
        return list(value) if isinstance(value, list) else []
    if field == "is_automated":
        return bool(value)
    if field in ("estimated_duration_minutes", "assignee_id"):
        return value
    return value or None


def diff_versions(
    before: Any, after: Any, *, field_names: Optional[Mapping[str, str]] = None,
    people: Optional[Mapping[str, str]] = None, block_names: Optional[Mapping[str, str]] = None,
    file_names: Optional[Mapping[str, str]] = None,
) -> list[dict[str, Any]]:
    """Every field that differs from ``before`` to ``after``, in ``DIFF_FIELDS`` order.

    Each entry is ``{field, label, before, after}``; ``steps``, ``parameters``,
    ``requirement_links``, ``custom_fields`` and ``file_ids`` (as ``files``)
    carry their own list instead of before / after. ``steps`` also says which
    shared steps came, went or changed version, when some did, even where the
    text is the same. ``field_names`` and ``people``: :func:`diff_custom_fields`;
    ``block_names``: :func:`diff_shared_steps`; ``file_names``: :func:`diff_files`.
    """
    changes: list[dict[str, Any]] = []
    for field, label in DIFF_FIELDS:
        old, new = getattr(before, field, None), getattr(after, field, None)
        entry: dict[str, Any] = {"field": field, "label": label}
        if field == "steps":
            entry["steps"] = diff_steps(old, new)
            shared = diff_shared_steps(old, new, names=block_names or {})
            if shared:
                changes.append({**entry, "shared_steps": shared})
                continue
        elif field == "parameters":
            entry["parameters"] = diff_parameters(old, new)
        elif field == "requirement_links":
            if not isinstance(old, list) or not isinstance(new, list):
                continue
            entry["requirement_links"] = diff_requirement_links(old, new)
        elif field == "custom_fields":
            entry["custom_fields"] = diff_custom_fields(old, new, names=field_names or {}, people=people or {})
        elif field == "file_ids":
            files = diff_files(old, new, names=file_names or {})
            if files:
                changes.append({**entry, "files": files})
            continue
        elif field == "assignee_id" and not (getattr(before, "source", None) and getattr(after, "source", None)):
            continue
        else:
            if field == "is_automated" and (old is None or new is None):
                continue
            was, now = _plain(field, old), _plain(field, new)
            if was == now:
                continue
            entry.update(before=was, after=now)
        if field in entry and not entry[field]:
            continue
        changes.append(entry)
    return changes
