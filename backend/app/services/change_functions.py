"""Recover complete function spans from bounded source blobs without running them."""

from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re

# Only accept recognizable headers. Ambiguous or incomplete blocks get
# their numbered changes only. The lexer ignores strings and comments.
_BRACED = {
    ".js",
    ".mjs",
    ".cjs",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".cs",
    ".go",
    ".rs",
    ".kt",
}
_NAME = re.compile(r"\b(?:function\s*\*?|func|fun|fn)\s+[\w$]+\s*\(")
_METHOD = re.compile(r"[\w$<>.,:?\[\]\s]+\([^;{}]*\)\s*(?::[^;{}]+|throws\s+[^;{}]+)?$")
_CONTROL = {"for", "if", "while", "catch", "switch", "synchronized", "with", "try"}


def _header(text: str) -> bool:
    text = text.strip()
    if not text or len(text) > 1024 or text.split("(", 1)[0].strip() in _CONTROL:
        return False
    return bool(
        _NAME.search(text)
        or _METHOD.fullmatch(text)
        or (text.endswith("=>") and "=" in text[:-2])
    )


def _braced(content: str) -> list[tuple[int, int]]:
    stack: list[int | None] = []
    spans: list[tuple[int, int]] = []
    quote = ""
    comment = False
    for number, line in enumerate(content.split("\n"), 1):
        index = 0
        while index < len(line):
            if comment:
                close = line.find("*/", index)
                if close < 0:
                    break
                comment = False
                index = close + 2
                continue
            char = line[index]
            if quote:
                if char == "\\":
                    index += 2
                    continue
                if char == quote:
                    quote = ""
            elif line.startswith("//", index):
                break
            elif line.startswith("/*", index):
                comment = True
                index += 2
                continue
            elif char in "'\"`":
                quote = char
            elif char == "{":
                stack.append(
                    number if index <= 1024 and _header(line[:index]) else None
                )
            elif char == "}":
                if not stack:
                    return []
                first = stack.pop()
                if first is not None:
                    spans.append((first, number))
            index += 1
    return [] if stack or comment or quote else spans


def function_spans(path: str, content: str) -> list[tuple[int, int]]:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in _BRACED:
        return sorted(_braced(content))
    if suffix not in (".py", ".pyi"):
        return []
    try:
        tree = ast.parse(content)
    except SyntaxError, ValueError, RecursionError, OverflowError:
        return []
    return sorted(
        {
            (
                min([node.lineno, *(d.lineno for d in node.decorator_list)]),
                node.end_lineno,
            )
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.end_lineno
        }
    )
