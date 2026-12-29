"""Keep every tool result and resource within one size, and say so when something was left out.

An assistant's client has its own limit on what one result may hold (Claude
Code moves a longer text to a file), and past it the client decides what the
model sees. This server cuts first, so it decides what goes: the parts that say what the result is always stay, and the
result states that it was cut, by how much, and how to ask for less.

The limit is ``TESTLOOKUP_MCP_MAX_RESULT_CHARS``. It counts the characters of
the text the model reads. What happens above it depends on the result:

* **Markdown** loses lines from the middle. The start holds the heading, the
  totals and the first (newest, worst) rows; the end holds the review state,
  the AI disclaimer and the statement that report text is data. A cut never
  falls inside a ``<test-output>`` block without closing it.
* **A JSON object** loses whole fields, largest first, never part of a list.
  Half a list reads like a whole one: a time series without its newest days
  is a different trend, and a page without its last rows hides them for good,
  because the next page starts after them. The caller can ask for less.
* **A resource** has no arguments to ask for less with, so it keeps the first
  rows of its longest list, says how many of how many, and names the tool that
  reads the rest.
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable
from typing import Any

from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel

import untrusted
from config import settings

#: The key a cut JSON result or resource says so under. Always its first key.
CUT_KEY = "cut_to_fit"
#: How much of a markdown result's end is kept.
TAIL_CHARS = 4_000
#: Long texts in a resource are shortened to these lengths, in turn, before rows are dropped.
TEXT_LENGTHS = (10_000, 2_000)
#: The last resort for a resource whose lists cannot shrink any further.
SHORTEST_TEXT = 500
#: How many of the fields left out of a JSON object are named.
FIELDS_NAMED = 10
#: A text field is left out rather than shortened to less than this.
SHORTEST_EXCERPT = 6_000
#: Left free for the closing and opening marks around a cut, and for a notice the cut removed.
_MARKS_ROOM = 80
_NOTICE_ROOM = max(len(untrusted.NOTICE), len(untrusted.BLANKET_NOTICE)) + 2
#: How far back from the limit a cut inside one long line looks for a space.
_WORD_SEARCH = 400

#: What makes a tool return less, in the order it is suggested.
_LESS = {
    "size": "a smaller `size`",
    "limit": "a smaller `limit`",
    "top": "a smaller `top`",
    "top_n": "a smaller `top_n`",
    "slowest": "a smaller `slowest`",
    "days": "fewer `days`",
    "status": "a `status`",
    "resolution_status": "a `resolution_status`",
    "category": "a `category`",
    "entity_types": "fewer `entity_types`",
    "suite_name": "a `suite_name`",
    "suite": "a `suite`",
    "branch": "a `branch`",
    "include_steps": "`include_steps` off",
    "include_history": "`include_history` off",
}
_FENCE = re.compile(r"^```", re.MULTILINE)


def how_to_ask_for_less(function: Callable[..., Any], *, read_only: bool) -> str:
    """The sentence a cut result ends its statement with, true for this tool.

    Only a tool that changes nothing is ever suggested again: repeating a write
    to see the rest of its answer would do the write twice.
    """
    if not read_only:
        return (
            "This tool can change data, so do not call it again to see the rest: "
            "use a tool that reads, or open the record in TestLookup."
        )
    names = inspect.signature(function).parameters
    ways = [text for name, text in _LESS.items() if name in names]
    if not ways:
        return "This tool has no setting that returns less: open the record in TestLookup for the rest."
    listed = ways[0] if len(ways) == 1 else f"{', '.join(ways[:-1])} or {ways[-1]}"
    paged = " The next page does not hold what was left out here." if {"page", "cursor"} & set(names) else ""
    return f"To see the rest, call this tool again with {listed}.{paged}"


# ── Markdown ─────────────────────────────────────────────────────────────────


def _left_open(text: str) -> tuple[bool, bool]:
    """Whether ``text`` ends inside a ``<test-output>`` block, and inside a code fence."""
    return text.count(untrusted.OPEN) > text.count(untrusted.CLOSE), len(_FENCE.findall(text)) % 2 == 1


def _head_end(text: str, most: int) -> int:
    """Where to stop, at ``most`` or before it: a line's end, or a word's end inside one very long line."""
    line = text.rfind("\n", 0, most + 1)
    if line >= most // 2:
        return line
    words = [text.rfind(space, max(0, most - _WORD_SEARCH), most + 1) for space in " \n\t"]
    if max(words) > 0:
        return max(words)
    # One unbroken run of characters. Do not stop inside a delimiter.
    start = text.rfind("<", max(0, most - len(untrusted.CLOSE)), most)
    piece = text[start:most]
    if start > 0 and (untrusted.OPEN.startswith(piece) or untrusted.CLOSE.startswith(piece)):
        return start
    return most


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _text_statement(total: int, limit: int, lines: int, characters: int, advice: str) -> str:
    return (
        f"_Cut to fit: this result was {total:,} characters and the limit is {limit:,}. "
        f"Left out here: {_count(lines, 'line')} ({characters:,} characters); the end of the result follows. {advice}_"
    )


def cut_text(text: str, limit: int, advice: str) -> str:
    """``text`` in at most ``limit`` characters: its start, a statement of what is missing, its end."""
    if len(text) <= limit:
        return text
    widest = len(_text_statement(len(text), limit, len(text), len(text), advice))
    room = limit - widest - _MARKS_ROOM - _NOTICE_ROOM
    window = len(text) - min(TAIL_CHARS, limit // 5)
    newline = text.find("\n", window)
    tail_start = newline + 1 if newline >= 0 else len(text)
    head_end = _head_end(text, max(0, room - (len(text) - tail_start)))

    head = text[:head_end].rstrip("\n")
    in_block, in_fence = _left_open(head)
    head += ("\n```" if in_fence else "") + (f"\n{untrusted.CLOSE}" if in_block else "")
    in_block, in_fence = _left_open(text[:tail_start])
    tail = (f"{untrusted.OPEN}\n" if in_block else "") + ("```\n" if in_fence else "") + text[tail_start:]

    missing = text[head_end:tail_start]
    statement = _text_statement(len(text), limit, max(1, missing.strip("\n").count("\n") + 1), len(missing), advice)
    # The statement that report text is data is normally in the end that was kept; put it back when it was not.
    return untrusted.finalize(f"{head}\n\n{statement}\n\n{tail}".rstrip("\n"))


# ── JSON ─────────────────────────────────────────────────────────────────────


def _compact(value: Any) -> str:
    """``value`` as the SDK writes a JSON tool result: no spaces, characters as they are."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


def cut_object(data: dict[str, Any], limit: int, advice: str) -> dict[str, Any]:
    """``data`` in at most ``limit`` characters: whole fields leave, largest first, and are listed."""
    total = len(_compact(data))
    if total <= limit:
        return data
    kept = dict(data)
    left_out: list[str] = []

    def result() -> dict[str, Any]:
        listed = "; ".join(left_out[:FIELDS_NAMED])
        if len(left_out) > FIELDS_NAMED:
            listed += f"; and {_count(len(left_out) - FIELDS_NAMED, 'more field')}"
        message = (
            f"This result was {total:,} characters and the limit is {limit:,}. "
            f"Left out or shortened: {listed}. The other fields are complete. {advice}"
        )
        return {CUT_KEY: message, **kept}

    # What each field takes: its name, its value and a comma (the two braces of the one-field object, less one).
    sizes = {name: len(_compact({name: value})) - 1 for name, value in data.items() if name != untrusted.NOTICE_KEY}
    rest = total
    for name in sorted(sizes, key=lambda key: sizes[key], reverse=True):
        value, size = kept.pop(name), sizes[name]
        rest -= size
        left_out.append(f"`{name}` ({size:,} characters")
        if rest > limit:  # Not there yet, whatever the statement will say.
            left_out[-1] += f", {_count(len(value), 'item')})" if isinstance(value, (list, tuple)) else ")"
            continue
        room = limit - len(_compact(result())) - _MARKS_ROOM
        if isinstance(value, (list, tuple)):
            left_out[-1] += f", {_count(len(value), 'item')}"
            if fits := int(len(value) * max(0, room) / size * 0.9):
                left_out[-1] += f", of which about {fits:,} would fit"
        left_out[-1] += ")"
        if isinstance(value, str) and room >= SHORTEST_EXCERPT:
            # Text can be shortened and still be read. In JSON it is longer than it is, so take its share of the room.
            entry, left_out[-1] = left_out[-1], f"`{name}` (shortened from {len(value):,} characters)"
            kept[name] = cut_text(value, int(room * len(value) / size) - _MARKS_ROOM, advice)
            if len(_compact(result())) > limit:
                del kept[name]
                left_out[-1] = entry
        if len(_compact(result())) <= limit:
            break
    return result()


def fits(result: BaseModel) -> bool:
    """Whether a tool's typed result is within the limit as the SDK writes it."""
    limit = settings.mcp_max_result_chars
    return not limit or len(_compact(result.model_dump(mode="json"))) <= limit


def text_that_fits(text: str, result: BaseModel, advice: str) -> str:
    """``text``, one field of a typed ``result``, cut until the whole result is within the limit.

    For a tool whose result has a fixed shape, so nothing can be added to it to say that it was cut:
    the statement goes into the text. JSON writes some characters as two or six, so how much text fits
    depends on what is in it: it is found by halving.
    """
    if fits(result):
        return text
    room = settings.mcp_max_result_chars - (len(_compact(result.model_dump(mode="json"))) - len(_compact(text)))
    best, low, high = cut_text(text, 0, advice), 0, max(0, room)
    while low < high:
        middle = (low + high + 1) // 2
        cut = cut_text(text, middle, advice)
        if len(_compact(cut)) <= room:
            best, low = cut, middle
        else:
            high = middle - 1
    return best


def cut_reply(reply: CallToolResult, limit: int, advice: str) -> CallToolResult:
    """A tool's own ``CallToolResult``: its text is cut, its typed fields keep the shape the tool declares."""
    changed: dict[str, str] = {}
    content = []
    for item in reply.content:
        if isinstance(item, TextContent) and len(item.text) > limit:
            changed[item.text] = cut_text(item.text, limit, advice)
            item = item.model_copy(update={"text": changed[item.text]})
        content.append(item)
    if not changed:
        return reply
    structured = reply.structured_content
    if isinstance(structured, dict):
        structured = {
            key: changed.get(value, value) if isinstance(value, str) else value for key, value in structured.items()
        }
    return reply.model_copy(update={"content": content, "structured_content": structured})


def limiter(function: Callable[..., Any], annotations: Any = None) -> Callable[[Any], Any]:
    """What ``untrusted.MarkedTools`` passes each result of ``function`` through."""
    advice = how_to_ask_for_less(function, read_only=getattr(annotations, "read_only_hint", None) is True)

    def fit(result: Any) -> Any:
        limit = settings.mcp_max_result_chars
        if not limit:
            return result
        if isinstance(result, str):
            return cut_text(result, limit, advice)
        if isinstance(result, dict):
            return cut_object(result, limit, advice)
        if isinstance(result, CallToolResult):
            return cut_reply(result, limit, advice)
        return result

    return fit


# ── Resources ────────────────────────────────────────────────────────────────


def _shorten(value: Any, longest: int) -> Any:
    """``value`` with every text over ``longest`` characters shortened, each saying by how much."""
    if isinstance(value, str) and len(value) > longest:
        return f"{value[:longest]}… [{len(value) - longest:,} more characters]"
    if isinstance(value, dict):
        return {key: _shorten(item, longest) for key, item in value.items()}
    if isinstance(value, list):
        return [_shorten(item, longest) for item in value]
    return value


def _longest_list(value: Any, path: str = "") -> tuple[int, str, list[Any]] | None:
    """The list with the most characters in it that still has two rows: ``(size, where it is, the list)``."""
    found = []
    if isinstance(value, dict):
        found = [_longest_list(item, f"{path}.{key}" if path else str(key)) for key, item in value.items()]
    elif isinstance(value, list):
        if len(value) > 1:
            return len(_compact(value)), path, value
        found = [_longest_list(item, f"{path}[{index}]") for index, item in enumerate(value)]
    return max((item for item in found if item is not None), key=lambda item: item[0], default=None)


def json_document(body: dict[str, Any], more: str) -> str:
    """A resource's JSON text, at most the limit long. ``more`` says where the rest can be read."""
    text = json.dumps(body, indent=2, default=str)
    limit = settings.mcp_max_result_chars
    if not limit or len(text) <= limit:
        return text
    total = len(text)
    text = _compact(body)
    if len(text) <= limit:
        return text  # Nothing is missing: only the indentation went.

    plain = json.loads(text)
    shown: dict[str, tuple[int, int]] = {}
    longest_text: int | None = None

    def document() -> str:
        cuts = [f"the first {few:,} of {many:,} rows of `{path}` are shown" for path, (few, many) in shown.items()]
        if longest_text:
            cuts.append(f"texts longer than {longest_text:,} characters are shortened")
        message = f"This resource was {total:,} characters and the limit is {limit:,}: {'; '.join(cuts)}. {more}"
        return _compact({CUT_KEY: message, **plain})

    for longest in TEXT_LENGTHS:
        whole = json.loads(text)
        plain = _shorten(whole, longest)
        longest_text = longest if plain != whole else None
        if len(document()) <= limit:
            return document()

    while (excess := len(document()) - limit) > 0:
        longest_list = _longest_list(plain)
        if longest_list is None:
            break
        _, path, rows = longest_list
        many = shown.get(path, (0, len(rows)))[1]
        while len(rows) > 1 and excess > 0:
            excess -= len(_compact(rows.pop())) + 1
        shown[path] = (len(rows), many)
    if len(document()) <= limit:
        return document()

    plain, longest_text = _shorten(plain, SHORTEST_TEXT), SHORTEST_TEXT
    if len(document()) <= limit:
        return document()
    # Not a list and not a text: a record with thousands of fields. Say so rather than send it.
    return _compact(cut_object(body, limit, more))
