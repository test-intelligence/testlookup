"""Read a Gherkin ``.feature`` file as test cases, one for each scenario (TM-1 I6).

Cucumber's own parser reads the file, so every keyword of every language it
knows is read as Cucumber reads it. What becomes what:

* a scenario: a case. Its name is the title, its description the description.
* its ``Given`` / ``When`` / ``Then`` lines: one step each, the keyword kept. A
  table or a doc string under a line stays in the step, as it is written.
* the ``Background`` lines of the feature and of the rule: the preconditions.
* a scenario outline: ONE case. Each column of its ``Examples`` is a parameter
  with its values in the order of the rows, and the tables are the test data.
* tags of the feature, the rule, the scenario and its examples: tags, without ``@``.
* the feature's name: the suite, as for a Cucumber report. The rule: the objective.

The feature's own description and the comments are not imported; the header
report says so. A row of the import is a scenario, and its number is the line
the scenario starts on.

Pure: text in, rows of text by column out (the columns of ``check_row``).
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass, field
from typing import Any, Iterator

from gherkin.errors import (
    AstBuilderException,
    CompositeParserException,
    NoSuchLanguageException,
    ParserError,
    ParserException,
    UnexpectedEOFException,
)
from gherkin.parser import Parser

NOT_UTF8 = "A feature file must be UTF-8 text."
NO_SCENARIO = "The feature file has no scenario."
NOT_READABLE = "The feature file could not be read. {problems}"
UNEXPECTED = "Line {line}: '{text}' is not expected here."
UNEVEN_TABLE = "Line {line}: the rows of this table do not have the same number of cells."
UNKNOWN_LANGUAGE = "Line {line}: Gherkin does not have the language in '{text}'."
ENDS_EARLY = "The file ends before it is complete."
MORE_PROBLEMS = "And {count} more."
#: What a refusal lists, and how much of a line it shows.
PROBLEMS_LISTED, LINE_SHOWN = 3, 80

#: What the parts of a file are called in the header report.
FEATURE, RULE, BACKGROUND, SCENARIO, STEPS, EXAMPLES, TAGS = (
    "Feature", "Rule", "Background", "Scenario", "Steps", "Examples", "Tags",
)
FEATURE_DESCRIPTION, COMMENTS = "Feature description", "Comments"

Row = tuple[int, dict[str, str]]


class FeatureError(ValueError):
    """The file cannot be read; the text says where and why."""


@dataclass
class FeatureFile:
    """The scenarios of a file as rows, and which parts of the file they were read from."""

    rows: list[Row] = field(default_factory=list)
    read: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Around:
    """What a scenario takes over from the feature and the rule it is in."""

    suite: str
    objective: str = ""
    background: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


def read_feature(content: bytes) -> FeatureFile:
    """Every scenario of the file, in its order. :class:`FeatureError` when it is no feature file or has none."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FeatureError(NOT_UTF8) from None
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    document = _parsed(text, lines)
    feature = document.get("feature")
    rows = list(_scenarios(feature, _Around(suite=feature["name"]), lines)) if feature else []
    if not feature or not rows:
        raise FeatureError(NO_SCENARIO)
    filled = {column for _line, row in rows for column in row}
    read = {
        FEATURE: "suite_name" in filled, RULE: "objective" in filled, BACKGROUND: "preconditions" in filled,
        SCENARIO: True, STEPS: "steps_json" in filled, EXAMPLES: "test_data" in filled, TAGS: "tags" in filled,
    }
    left_out = {FEATURE_DESCRIPTION: feature["description"].strip(), COMMENTS: document["comments"]}
    return FeatureFile(rows, [name for name, there in read.items() if there],
                       [name for name, there in left_out.items() if there])


def _parsed(text: str, lines: list[str]) -> Any:
    try:
        return Parser().parse(text)
    except ParserError as exc:
        found = exc.errors if isinstance(exc, CompositeParserException) else [exc]
        problems = list(dict.fromkeys(_problem(one, lines) for one in found))
        listed = problems[:PROBLEMS_LISTED]
        if len(problems) > len(listed):
            listed.append(MORE_PROBLEMS.format(count=len(problems) - len(listed)))
        raise FeatureError(NOT_READABLE.format(problems=" ".join(listed))) from None


def _problem(exc: ParserError, lines: list[str]) -> str:
    if isinstance(exc, UnexpectedEOFException) or not isinstance(exc, ParserException):
        return ENDS_EARLY
    line = exc.location["line"]
    text = textwrap.shorten(lines[line - 1] if line <= len(lines) else "", LINE_SHOWN, placeholder=" ...")
    if isinstance(exc, AstBuilderException):
        return UNEVEN_TABLE.format(line=line)
    if isinstance(exc, NoSuchLanguageException):
        return UNKNOWN_LANGUAGE.format(line=line, text=text)
    return UNEXPECTED.format(line=line, text=text)


def _scenarios(container: Any, around: _Around, lines: list[str]) -> Iterator[Row]:
    """The scenarios of a feature or a rule, those of its rules included."""
    tags = (*around.tags, *_tags(container))
    background = around.background
    for child in container["children"]:
        if "background" in child:                          # comes before every scenario it is for
            background = (*background, *_background(child["background"], lines))
        elif "rule" in child:
            rule = child["rule"]
            yield from _scenarios(rule, _Around(around.suite, _about(rule), background, tags), lines)
        else:
            scenario = child["scenario"]
            yield scenario["location"]["line"], _row(
                scenario, _Around(around.suite, around.objective, background, tags), lines)


def _row(scenario: Any, around: _Around, lines: list[str]) -> dict[str, str]:
    examples = [table for table in scenario["examples"] if table.get("tableHeader")]
    steps = [{"action": _step(step, lines)} for step in scenario["steps"]]
    parameters = _parameters(examples)
    tags = (*around.tags, *_tags(scenario), *(tag for table in scenario["examples"] for tag in _tags(table)))
    row = {
        "title": scenario["name"],
        "suite_name": around.suite,
        "objective": around.objective,
        "preconditions": "\n".join(around.background),
        "description": _dedented(scenario["description"]),
        "steps_json": json.dumps(steps, ensure_ascii=False) if steps else "",
        "parameters_json": json.dumps(parameters, ensure_ascii=False) if parameters else "",
        "test_data": "\n\n".join(_examples(table, lines) for table in examples),
        "tags": ";".join(dict.fromkeys(tags)),
    }
    return {column: text for column, text in row.items() if text}


def _tags(node: Any) -> list[str]:
    return [tag["name"].removeprefix("@") for tag in node["tags"]]


def _dedented(text: str) -> str:
    return textwrap.dedent(text).strip()


def _about(node: Any) -> str:
    """The name of a part, and its description under it."""
    return "\n".join(filter(None, (node["name"], _dedented(node["description"]))))


def _background(node: Any, lines: list[str]) -> list[str]:
    return [*filter(None, (_about(node),)), *(_step(step, lines) for step in node["steps"])]


def _step(step: Any, lines: list[str]) -> str:
    """``Given a user``, and under it the table or the doc string that belongs to the line. ``*`` is no word: left out."""
    said = step["text"] if step["keyword"].strip() == "*" and step["text"] else step["keyword"] + step["text"]
    parts = [said.strip()]
    if "dataTable" in step:
        parts += _table(step["dataTable"]["rows"], lines)
    if "docString" in step:
        doc = step["docString"]
        parts += [doc["delimiter"] + doc.get("mediaType", ""), doc["content"], doc["delimiter"]]
    return "\n".join(parts)


def _table(rows: list[Any], lines: list[str]) -> list[str]:
    """The rows as the file has them: the author lined them up."""
    return [lines[row["location"]["line"] - 1].strip() for row in rows]


def _examples(table: Any, lines: list[str]) -> str:
    return "\n".join([*filter(None, (_about(table),)), *_table([table["tableHeader"], *table["tableBody"]], lines)])


def _parameters(examples: list[Any]) -> list[dict[str, Any]]:
    """A parameter for each named column. Its value has one line, as the form edits it: ``alice | bob``."""
    values: dict[str, list[str]] = {}
    for table in examples:
        names = [cell["value"] for cell in table["tableHeader"]["cells"]]
        for name in filter(None, names):
            values.setdefault(name, [])
        for row in table["tableBody"]:
            for name, cell in zip(names, row["cells"]):
                if name:
                    values[name].append(_cell(cell["value"]))
    return [{"name": name, "value": " | ".join(found) or None} for name, found in values.items()]


def _cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "\\n")


def size_of(row: dict[str, str]) -> int:
    """How much text a row is: a background or a tag of the feature counts in each of its scenarios."""
    return sum(map(len, row.values()))

