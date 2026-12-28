"""Shared steps: their flag, limits, sentences, and how a test case's steps name them (TM-6 L2). Pure.

A test case keeps the text of every step it has. A step that comes from a
shared block also says which one and at which version, in ``shared_block_id``
and ``shared_block_version``. So everything that reads steps (the export, a
test run, duplicate detection, a comparison) finds them in full, and an older
version of a case reads as it did, whatever happens to the block.

The steps of one use stand together, in the block's order, with its text.
:func:`checked` keeps it so.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence

FLAG = "test_case_shared_steps"

#: ``entity_type`` of a block's rows in the audit trail.
ENTITY = "shared_steps"

NAME_MAX = 100
DESCRIPTION_MAX = 500
#: The most steps one block has.
STEPS_MAX = 50
#: The most blocks one project has.
MAX_BLOCKS = 500
#: The most test cases one answer names as users of a block.
USES_MAX = 1_000

BLOCK_ID, BLOCK_VERSION = "shared_block_id", "shared_block_version"
#: What the column holds.
VERSION_MAX = 2_147_483_647

OFF = "Shared steps are off for this project."
NEEDS_PROJECT = "Choose a project: shared steps are per project."
NOT_FOUND = "Shared steps not found"
NAME_EMPTY = "Give the shared steps a name."
NAME_LONG = "The name of shared steps is at most 100 characters."
NO_STEPS = "Add at least one step."
STEPS_TOO_MANY = "Shared steps have at most 50 steps."
TOO_MANY = "A project has at most 500 sets of shared steps."
TAKEN = "There are already shared steps named \"{name}\"."
STALE = "Somebody else changed these shared steps. Reload them before you save."
GONE = "These shared steps were removed. Reload the page."
HALF_A_LINK = "shared_block_id and shared_block_version go together."
UNKNOWN = "A step names shared steps that are not in this project."
VERSION_UNKNOWN = "\"{name}\" has no version {version}."
REMOVED = "The shared steps \"{name}\" were removed, so a test case cannot start to use them."
CHANGED_IN_CASE = (
    "The steps of \"{name}\" are shared and cannot be changed in one test case. Change them on the Shared steps tab, "
    "or unlink them first."
)


class SharedStepError(ValueError):
    """Steps the rules refuse; its text is the sentence to show."""


@dataclass(frozen=True)
class Link:
    """The block, and the version of it, that a step comes from."""
    block_id: str
    version: int


def name_key(name: str) -> str:
    """Two names that differ only in capitals are the same."""
    return name.lower()


def clean_name(value: Any) -> str:
    name = " ".join(unicodedata.normalize("NFC", str(value or "")).split())
    if not name:
        raise SharedStepError(NAME_EMPTY)
    if len(name) > NAME_MAX:
        raise SharedStepError(NAME_LONG)
    return name


def _steps(steps: Any) -> list[dict[str, Any]]:
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _action(step: Mapping[str, Any]) -> str:
    return str(step.get("action") or "").strip()


def _reads(step: Mapping[str, Any]) -> tuple[str, str]:
    """What a person reads in a step."""
    return _action(step), str(step.get("expected_result") or "").strip()


def same_text(steps: Any, others: Any) -> bool:
    """Whether two lists of steps read the same, wherever they come from."""
    return [_reads(step) for step in _steps(steps)] == [_reads(step) for step in _steps(others)]


def clean_steps(steps: Any) -> list[dict[str, Any]]:
    """A block's steps as they are kept: 1 to 50, numbered, those without an action left out."""
    kept = [step for step in _steps(steps) if _action(step)]
    if not kept:
        raise SharedStepError(NO_STEPS)
    if len(kept) > STEPS_MAX:
        raise SharedStepError(STEPS_TOO_MANY)
    return [
        {"step_number": number, "action": _action(step),
         "expected_result": str(step.get("expected_result") or "").strip() or None}
        for number, step in enumerate(kept, start=1)
    ]


def link_of(step: Mapping[str, Any]) -> Optional[Link]:
    block_id, version = step.get(BLOCK_ID), step.get(BLOCK_VERSION)
    return Link(str(block_id), int(version)) if block_id and version else None


def link_keys(link: Optional[Link]) -> dict[str, Any]:
    """What a step says of the block it comes from; nothing for a case's own step."""
    return {} if link is None else {BLOCK_ID: link.block_id, BLOCK_VERSION: link.version}


def read_link(item: Mapping[str, Any]) -> Optional[Link]:
    """The link a step of a file names; ``None`` for anything that is not one."""
    block_id, version = item.get(BLOCK_ID), item.get(BLOCK_VERSION)
    if not isinstance(block_id, str) or not block_id or type(version) is not int or not 1 <= version <= VERSION_MAX:
        return None
    return Link(block_id, version)


def links_in(lists: Iterable[Any]) -> set[Link]:
    """Every block and version that the steps of these lists name."""
    return {link for steps in lists for step in _steps(steps) if (link := link_of(step)) is not None}


def _unlinked(step: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in step.items() if key not in (BLOCK_ID, BLOCK_VERSION)}


def without_links(steps: Any) -> list[dict[str, Any]]:
    """The same steps, as a case's own."""
    return [_unlinked(step) for step in _steps(steps)]


def linked(steps: Sequence[Mapping[str, Any]], link: Link) -> list[dict[str, Any]]:
    """A block's steps as a case holds them."""
    return [{**_unlinked(step), **link_keys(link)} for step in steps]


def _runs(steps: Sequence[dict[str, Any]]) -> Iterator[tuple[Optional[Link], list[dict[str, Any]]]]:
    """The steps in order, cut where the link changes."""
    held: list[dict[str, Any]] = []
    of: Optional[Link] = None
    for step in steps:
        link = link_of(step)
        if held and link != of:
            yield of, held
            held = []
        held.append(step)
        of = link
    if held:
        yield of, held


def _uses(run: Sequence[dict[str, Any]], size: int) -> Iterator[Sequence[dict[str, Any]]]:
    """The same block twice in a row reads as one run: its steps, ``size`` at a time."""
    step = max(size, 1)
    for start in range(0, len(run), step):
        yield run[start:start + step]


def _numbered(steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{**step, "step_number": number} for number, step in enumerate(steps, start=1)]


def checked(
    steps: Any, contents: Mapping[Link, Sequence[Mapping[str, Any]]], names: Mapping[str, str], *,
    refuse: bool = True,
) -> list[dict[str, Any]]:
    """A test case's steps, with every use of a block complete and in the block's own text.

    ``contents``: the steps of each version the case names. A use that reads
    differently is refused, or with ``refuse=False`` becomes the case's own
    steps. A case without shared steps comes back as it was sent.
    """
    sent = _steps(steps)
    if not any(link_of(step) for step in sent):
        return without_links(sent)
    kept: list[dict[str, Any]] = []
    for link, run in _runs(sent):
        if link is None:
            kept += without_links(run)
            continue
        content = contents.get(link)
        for use in _uses(run, len(content or ())):
            if content is not None and same_text(list(use), list(content)):
                kept += linked(content, link)
            elif refuse:
                raise SharedStepError(CHANGED_IN_CASE.format(name=names.get(link.block_id, "")))
            else:
                kept += without_links(list(use))
    return _numbered(kept)


def at_version(
    steps: Any, block_id: str, version: int, content: Sequence[Mapping[str, Any]], sizes: Mapping[Link, int],
) -> Optional[list[dict[str, Any]]]:
    """The case's steps with every use of the block at ``version``; ``None`` when they are already.

    ``sizes``: how many steps each version the case names has.
    """
    kept: list[dict[str, Any]] = []
    changed = False
    for link, run in _runs(_steps(steps)):
        if link is None or link.block_id != block_id or link.version == version:
            kept += run
            continue
        changed = True
        for _use in _uses(run, sizes.get(link, len(run))):
            kept += linked(content, Link(block_id, version))
    return _numbered(kept) if changed else None


def relinked(steps: Any, blocks: Mapping[Any, Any]) -> Any:
    """The steps with each block's id replaced by its new one; a step of a block that has none becomes the case's own."""
    if not isinstance(steps, list):
        return steps
    new = {str(old): str(block_id) for old, block_id in blocks.items()}
    kept: list[Any] = []
    for step in steps:
        if isinstance(step, dict) and step.get(BLOCK_ID):
            block_id = new.get(str(step[BLOCK_ID]))
            step = {**step, BLOCK_ID: block_id} if block_id else _unlinked(step)
        kept.append(step)
    return kept


def versions_used(steps: Any, block_id: str) -> list[int]:
    """The versions of a block that a case's steps come from, lowest first."""
    return sorted({link.version for link in links_in([steps]) if link.block_id == block_id})
