#!/usr/bin/env python3
"""Check that every Admin menu path in the docs and in the product names something that is on screen.

The sidebar item is **Admin**. Under it the app shows groups (Account, Project,
...) and, in each group, items (My API keys, Streaming API keys, ...). The docs
write such a path in one form:

    **Admin → Project → Streaming API keys**

Anything after the item (a tab, a card, a button) is on the page, not in the
menu, and is not checked. Text in an inline code span is not checked either:
that is where the docs quote a message of the product word for word.

The labels are read from the two files the app itself renders the menus from,
``frontend/src/components/layout/navConfig.ts`` and ``settingsNav.ts``, so a
renamed item fails this check until the docs follow.

A path fails when:

* it starts at ``Settings``: no menu has that name (the sidebar says Admin);
* its group or its item is not on screen, or the item is in another group;
* it leaves the group out (``Admin → Feature flags``);
* it uses another form, for example ``**Admin**, **AI agents**`` or
  ``**Admin**, then **AI agents**``.

The same holds for what the product itself says (issue 991): a message of the
backend, the web app, the CLI, the MCP server or a reporter that sends the
reader to a page names it as the screen does, ``Admin → AI → AI configuration``
(the CLI writes the same labels with ``>``, which every terminal can print).
There the check reads the text a person can meet, not the code around it:

* in Python, every string literal, docstrings included (the docstring of a
  route or of a command is its published description); ``#`` comments are not read;
* in TypeScript, JavaScript, Java and Go, everything but the comments.

Tests are not product text: a test may quote a stale path to show it is refused.
In product text one more form fails, the menu named with no page at all
("a QA lead can set one in Settings"): no menu has that name, and the reader is
not told which page.

Usage::

    python scripts/check_doc_menu_paths.py            # check the tracked docs and the product text
    python scripts/check_doc_menu_paths.py --docs     # the tracked docs only
    python scripts/check_doc_menu_paths.py --product  # the product text only
    python scripts/check_doc_menu_paths.py --list     # also print every path found
    python scripts/check_doc_menu_paths.py FILE...    # check these files only
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAV_CONFIG = ROOT / "frontend/src/components/layout/navConfig.ts"
SETTINGS_NAV = ROOT / "frontend/src/components/layout/settingsNav.ts"
sys.dont_write_bytecode = True

# What ``git ls-files`` is asked for. Markdown everywhere a reader meets it,
# plus the example configuration files whose comments say where a key comes from.
DOC_PATHSPECS = (
    "README.md",
    "GETTING_STARTED.md",
    "user-guide",
    "cli/README.md",
    "mcp/README.md",
    "client",
    "architecture",
    "docs",
    "frontend/src/content/guide",
)
DOC_SUFFIXES = {".md"}
# Not Markdown, but read as documentation: the comments name a menu path.
EXAMPLE_PREFIXES = ("client/examples/", "user-guide/reference/")
EXAMPLE_SUFFIXES = {".properties", ".yml", ".yaml", ".env", ".example"}
# Generated from the code or kept as a record of the past; not hand-written guidance.
SKIPPED_PREFIXES = ("docs/reference/",)

# Where the product's own sentences are written. `git ls-files` is asked for these.
PRODUCT_PATHSPECS = ("frontend/src", "backend/app", "cli", "mcp", "client")
PYTHON_SUFFIXES = {".py"}
# Languages whose comments are `//` and `/* */`.
C_STYLE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".java", ".go"}
PRODUCT_SUFFIXES = PYTHON_SUFFIXES | C_STYLE_SUFFIXES
# The guide is documentation, read by the docs half of this check.
PRODUCT_SKIPPED_PREFIXES = ("frontend/src/content/guide/",)
# A test is not product text: it may quote a stale path to show that it is refused.
_TEST_FOLDERS = {"tests", "test", "__tests__", "__fixtures__", "__mocks__"}
_TEST_NAME = re.compile(r"(?:^test_.*\.py|_test\.(?:py|go)|^conftest\.py|\.(?:test|spec)\.[cm]?[jt]sx?|Tests?\.java)$")

# The first entry of a Settings path in ANOTHER product's menu, and whose menu it
# is. Keep this list short: it is the only way past the check.
OTHER_PRODUCT_FIRST = {
    "Extensions": "Claude Desktop",
    "Developer": "Claude Desktop",
    "General": "a GitHub repository",
    "Code security": "a GitHub repository",
    "Rules": "a GitHub repository",
    "CI/CD": "a GitLab project",
}

SEPARATOR = r"(?:→|›|»|->|>)"
ROOT_WORD = r"(?:Admin|Settings)"
ARROW_START = re.compile(rf"(?<![\w/-])({ROOT_WORD})\s*{SEPARATOR}\s*")
NEXT_SEPARATOR = re.compile(rf"\s*{SEPARATOR}\s*")
# **Admin**, **X** / **Admin**, then **X** / **Admin** then **X** /
# **Admin** in the sidebar, then **X**
BOLD_CHAIN = re.compile(
    rf"\*\*({ROOT_WORD})\*\*"
    r"(?:\s*,\s*(?:and\s+)?(?:then\s+)?|\s+(?:and\s+)?then\s+|[^*.;:()|\n]{1,40}?,\s*(?:and\s+)?then\s+)"
    r"\*\*([^*\n]+)\*\*"
)
# **Settings, Account, My API keys**: the chain inside one bold span, with commas.
BOLD_COMMA_SPAN = re.compile(rf"\*\*({ROOT_WORD}),\s+([^*\n]+)\*\*")
# Settings, Feature flags: no emphasis at all.
PLAIN_COMMA = re.compile(r"(?<![\w*`/])Settings,\s+([A-Z][\w&()]*(?: [\w&()]+){0,3})")
# The root word is the end of an entry of a chain that started earlier
# ("Security → Settings → ...", "... → Pipeline Settings → ..."): not a root.
MID_CHAIN = re.compile(rf"{SEPARATOR}\s*(?:[A-Z][\w&]*\s+){{0,2}}$")
THE_FORM = "**Admin → Group → Item**"
# Product text only: the menu named with no page ("set one in Settings", "from the Settings UI").
BARE_SETTINGS = re.compile(
    rf"(?<!\w)((?i:in|under|from|via|through|open|opening)\s+(?:the\s+)?Settings)\b(?!\s*(?:{SEPARATOR}|,))"
)
# How source code writes a separator that is not the character itself.
_ESCAPED = {
    "&gt;": ">",
    "&amp;": "&",
    "&rsaquo;": "›",
    "&rarr;": "→",
    "&raquo;": "»",
    "\\u203a": "›",
    "\\u203A": "›",
    "\\u2192": "→",
    "\\u00bb": "»",
    "\\u00BB": "»",
}


@dataclass(frozen=True)
class Menu:
    """What is on screen: the sidebar labels and the Admin groups with their items."""

    sidebar: tuple[str, ...]
    admin: str
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def items(self) -> dict[str, list[str]]:
        """item label -> the groups that hold it."""
        found: dict[str, list[str]] = {}
        for group, items in self.groups.items():
            for item in items:
                found.setdefault(item, []).append(group)
        return found

    def canonical(self, item: str) -> str | None:
        groups = self.items.get(item)
        return f"{self.admin} → {groups[0]} → {item}" if groups else None


# A quoted label, on one line. Inside the quotes a backslash only ever starts an escape (`[^\\\n]`
# for every other character): with a plain `.` there, a backslash matched both ways
# and a long run of them with no closing quote took exponential time.
_LABEL = r"""\blabel:\s*(['"])((?:\\.|(?!\1)[^\\\n])*)\1"""
# An item's label follows its id; a tab's label (`{ to: ..., label: ... }`) does not.
_ID_THEN_LABEL = r"""\bid:\s*['"][\w-]+['"],\s*label:\s*(['"])((?:\\.|(?!\1)[^\\\n])*)\1"""


def _labels(source: str) -> list[tuple[int, str]]:
    """Every ``label: '...'`` of a TypeScript source, with its offset."""
    return [(m.start(), m.group(2).replace("\\'", "'")) for m in re.finditer(_LABEL, source)]


def load_menu(nav_config: str | None = None, settings_nav: str | None = None) -> Menu:
    """Read the labels from the two navigation files (or from the given sources)."""
    nav = NAV_CONFIG.read_text(encoding="utf-8") if nav_config is None else nav_config
    settings = SETTINGS_NAV.read_text(encoding="utf-8") if settings_nav is None else settings_nav

    items_start = nav.find("export const NAV_ITEMS")
    admin_start = nav.find("export const ADMIN_ITEM")
    if items_start < 0 or admin_start < items_start:
        raise ValueError("navConfig.ts: NAV_ITEMS or ADMIN_ITEM not found")
    admin_end = nav.find("\n}", admin_start)
    sidebar = tuple(m.group(2) for m in re.finditer(_ID_THEN_LABEL, nav[items_start:admin_start]))
    admin_labels = _labels(nav[admin_start:admin_end])
    if not sidebar or len(admin_labels) != 1:
        raise ValueError("navConfig.ts: no sidebar labels or no single Admin label found")

    groups_start = settings.find("export const SETTINGS_GROUPS")
    groups_end = settings.find("\n]", groups_start)
    if groups_start < 0 or groups_end < 0:
        raise ValueError("settingsNav.ts: SETTINGS_GROUPS not found")
    body = settings[groups_start:groups_end]
    groups: dict[str, list[str]] = {}
    current: list[str] | None = None
    for offset, label in _labels(body):
        after = body[offset:]
        line_end = after.find("\n")
        # A group's label is followed by its `items: [` on the next line.
        if re.match(r"\s*items:\s*\[", after[line_end + 1 :]):
            current = groups.setdefault(label, [])
        elif current is None:
            raise ValueError(f"settingsNav.ts: item {label!r} before any group")
        else:
            current.append(label)
    if not groups or any(not items for items in groups.values()):
        raise ValueError("settingsNav.ts: no groups, or a group without items")
    return Menu(sidebar=sidebar, admin=admin_labels[0][1], groups={g: tuple(i) for g, i in groups.items()})


@dataclass(frozen=True)
class Finding:
    line: int
    written: str
    problem: str | None  # None: the path is on screen

    def render(self, name: str) -> str:
        return f"{name}:{self.line}: \"{self.written}\" {self.problem}"


def _plain(text: str) -> str:
    """The line without emphasis marks, so `**Admin** → **AI**` reads as one chain."""
    return re.sub(r"\*+|(?<!\w)_|_(?!\w)", "", text)


def _leading_label(text: str, labels: list[str]) -> str | None:
    """The longest label `text` starts with, as a whole word."""
    for label in sorted(labels, key=len, reverse=True):
        if text.startswith(label) and not re.match(r"[\w&]", text[len(label) : len(label) + 1] or " "):
            return label
    return None


def _first_words(text: str) -> str:
    """What the reader would take as the next menu entry: up to the next separator or stop."""
    cut = re.split(rf"\s*{SEPARATOR}\s*|[.,;:()\[\]|`\"]|\s+(?:and|or|in|on|under|of|for|to|is|are|after|page|the)\b", text, maxsplit=1)[0]
    return " ".join(cut.split()[:5]).strip()


def _read_chain(rest: str, menu: Menu) -> tuple[list[str], int]:
    """The entries after the root, and how many characters of `rest` they take.

    An entry is a known label when the text starts with one, else the words up
    to the next separator. Reading stops after the first entry that is not
    followed by a separator.
    """
    known = list(menu.groups) + list(menu.items)
    entries: list[str] = []
    used = 0
    while True:
        text = rest[used:]
        entry = _leading_label(text, known) or _first_words(text)
        if not entry:
            break
        entries.append(entry)
        used += len(entry) if text.startswith(entry) else len(text) - len(text.lstrip()) + len(entry)
        following = NEXT_SEPARATOR.match(rest, used)
        if not following:
            break
        used = following.end()
    return entries, used


def _suggest(entries: list[str], menu: Menu) -> str:
    """The on-screen path the writer most likely meant, as a hint."""
    for entry in reversed(entries):
        path = menu.canonical(entry)
        if path:
            return f"; write **{path}**"
    for entry in entries:
        if entry in menu.groups:
            return f"; write **{menu.admin} → {entry} → <item>**"
    return f"; write it as {THE_FORM} with the labels in settingsNav.ts"


def _is_placeholder(entry: str) -> bool:
    """An entry the code fills in when it runs (`Admin → Integrations → {providerLabel(host)}`): nothing to compare."""
    return entry.startswith(("{", "${"))


def _judge(root: str, entries: list[str], menu: Menu) -> str | None:
    """Why this path is not on screen, or None when it is."""
    if root != menu.admin:
        return f"starts at {root}, which is not a menu (the sidebar item is {menu.admin}){_suggest(entries, menu)}"
    if not entries:
        return None
    first = entries[0]
    if _is_placeholder(first):
        return None
    if first not in menu.groups:
        if first in menu.items:
            return f"leaves out the group{_suggest([first], menu)}"
        return f"names \"{first}\", which is not a group under {menu.admin}{_suggest(entries, menu)}"
    if len(entries) == 1:
        return None
    second = entries[1]
    if _is_placeholder(second):
        return None
    if second not in menu.groups[first]:
        if second in menu.items:
            return f"puts \"{second}\" in the wrong group{_suggest([second], menu)}"
        return (
            f"names \"{second}\", which is not an item of {first} "
            f"(its items: {', '.join(menu.groups[first])})"
        )
    return None


def scan_line(text: str, menu: Menu, *, code: bool = False, product: bool = False) -> list[tuple[str, str | None]]:
    """Every menu path on one line, as (path as written, problem or None).

    ``code``: the line is source code with its comments taken out, so a list of
    names (``import { Search, Settings, Sparkles }``) and a type or a comparison
    (``useState<Settings>()``, ``x.Settings > 1``) are not sentences.
    ``product``: also refuse the menu named with no page ("in Settings").
    """
    found: list[tuple[str, str | None]] = []
    for match in BOLD_CHAIN.finditer(text):
        root, following = match.group(1), match.group(2).strip()
        # "**QA Lead**, **Admin**, **Viewer**": a list of roles or sidebar items, not a path.
        if following in menu.sidebar and root == menu.admin:
            continue
        entries = [following]
        suggestion = _suggest(entries, menu)
        found.append((match.group(0), f"is a menu path in another form{suggestion}"))
    for match in BOLD_COMMA_SPAN.finditer(text):
        entries = [part.strip() for part in match.group(2).split(",")]
        found.append((match.group(0), f"is a menu path in another form{_suggest(entries, menu)}"))
    for match in PLAIN_COMMA.finditer(text):
        following = match.group(1)
        if following.startswith(tuple(OTHER_PRODUCT_FIRST)):
            continue
        if code and re.search(r"[,{(\[]\s*$", text[: match.start()]):
            continue
        label = _leading_label(following, list(menu.groups) + list(menu.items))
        written = f"Settings, {label or following}"
        found.append((written, f"is a menu path in another form{_suggest([label or following], menu)}"))
    plain = _plain(text)
    for match in ARROW_START.finditer(plain):
        root = match.group(1)
        before = plain[: match.start()]
        if code:
            # `<Icon />Settings › AI`, `className="x">Settings › AI`: a `>` that closes a tag is not a separator.
            before = re.sub(r"(?<=[^\s-])>", "|", before)
        if MID_CHAIN.search(before):
            continue
        after_root = plain[match.start() + len(root) : match.start() + len(root) + 1]
        if code and (plain[max(match.start() - 1, 0) : match.start()] in ("<", ".") or after_root in (">", "-")):
            continue
        entries, used = _read_chain(plain[match.end() :], menu)
        written = plain[match.start() : match.end() + used].strip()
        if root != menu.admin and entries and entries[0].startswith(tuple(OTHER_PRODUCT_FIRST)):
            continue
        found.append((written, _judge(root, entries, menu)))
    if product:
        problem = (
            f"names Settings, which is not a menu (the sidebar item is {menu.admin}), and no page; "
            f"name the page as {menu.admin} → Group → Item"
        )
        found.extend((match.group(1), problem) for match in BARE_SETTINGS.finditer(text))
    return found


def _without_code_spans(line: str) -> str:
    """Blank out `inline code`: there the docs quote a message of the product word for word."""
    return re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group(0)), line)


def scan_text(text: str, menu: Menu, *, markdown: bool = True) -> list[Finding]:
    """Every menu path of a document.

    In Markdown an inline code span is skipped (a quoted message has to stay as
    the product prints it); a fenced block is read, because its comments are
    written for the reader (`# Admin → Account → My API keys`).
    """
    findings: list[Finding] = []
    fenced = False
    for number, line in enumerate(text.splitlines(), start=1):
        if markdown and line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if markdown and not fenced:
            line = _without_code_spans(line)
        findings.extend(Finding(number, written, problem) for written, problem in scan_line(line, menu))
    return findings


def _unescaped(text: str) -> str:
    """``Settings &gt; AI`` and ``Settings \\u203a AI`` as the reader sees them."""
    for written, shown in _ESCAPED.items():
        text = text.replace(written, shown)
    return text


_STRING_OPENING = re.compile(r"""(?i)[rbuft]*('''|\"\"\"|'|\")""")


def python_strings(source: str) -> list[list[tuple[int, str]]]:
    """The string literals of a Python source, as runs of (line, text on that line).

    Literals that the language joins (``"in Settings " "› AI"``, the parts of an
    f-string) are one run, so a path split over two of them is still one path.
    Comments are not in it. A source that cannot be tokenised is read line by
    line with its ``#`` comments cut off, so that nothing is skipped.
    """
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError):
        return [[(number, line.split("#", 1)[0])] for number, line in enumerate(source.splitlines(), start=1)]
    starts = {getattr(tokenize, name, None) for name in ("FSTRING_START", "TSTRING_START")} - {None}
    middles = {getattr(tokenize, name, None) for name in ("FSTRING_MIDDLE", "TSTRING_MIDDLE")} - {None}
    ends = {getattr(tokenize, name, None) for name in ("FSTRING_END", "TSTRING_END")} - {None}
    runs: list[list[tuple[int, str]]] = []
    run: list[tuple[int, str]] = []
    depth = 0

    def add(line: int, text: str) -> None:
        for offset, part in enumerate(text.split("\n")):
            run.append((line + offset, part.rstrip("\\")))

    for token in tokens:
        kind = token.type
        if kind == tokenize.STRING:
            opening = _STRING_OPENING.match(token.string)
            quote = opening.group(1) if opening else ""
            add(token.start[0], token.string[opening.end() if opening else 0 : len(token.string) - len(quote)])
        elif kind in starts:
            depth += 1
        elif kind in middles:
            add(token.start[0], token.string)
        elif kind in ends:
            depth -= 1
        elif depth > 0:
            # Inside a replacement field: `{name}` stands where the value will be.
            if kind == tokenize.OP and token.string in ("{", "}"):
                add(token.start[0], token.string)
        elif kind in (tokenize.NL, tokenize.COMMENT):
            continue
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return runs


def without_c_style_comments(source: str) -> str:
    """The source with its ``//`` and ``/* */`` comments blanked, line numbers kept.

    Quotes are followed only so that ``//`` inside a string (``'https://…'``) stays.
    """
    out: list[str] = []
    i, n, quote = 0, len(source), ""
    while i < n:
        ch = source[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                out.append(source[i : i + 2])
                i += 2
                continue
            if ch == quote or (ch == "\n" and quote != "`"):
                quote = ""
        elif source.startswith("//", i) and source[max(i - 1, 0) : i] != ":":
            end = source.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
            i = end
            continue
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append(re.sub(r"[^\n]", " ", source[i:end]))
            i = end
            continue
        elif ch in "'\"`":
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


# A line that ends in the middle of a path. A bare `>` also ends a JSX tag, so it counts only after a word and a space.
_CONTINUES = re.compile(rf"(?:\b{ROOT_WORD}|→|›|»|\w\s+->|\w\s+>)\s*$")


def scan_product_text(source: str, menu: Menu, suffix: str) -> list[Finding]:
    """Every menu path in the text of one product source file."""
    findings: list[Finding] = []
    if suffix in PYTHON_SUFFIXES:
        for run in python_strings(source):
            # One sentence may run over several lines of a literal: read the run as one line.
            parts = [(line, " ".join(_unescaped(text).split())) for line, text in run]
            joined = " ".join(text for _, text in parts)
            plain_parts = [_plain(text) for _, text in parts]
            plain = " ".join(plain_parts)
            starts: list[tuple[int, int]] = []
            offset = 0
            for (line, _), text in zip(parts, plain_parts):
                starts.append((offset, line))
                offset += len(text) + 1
            for written, problem in scan_line(joined, menu, product=True):
                at = max(plain.find(written), 0)
                line = [number for start, number in starts if start <= at][-1]
                findings.append(Finding(line, written, problem))
        return findings
    lines = [_unescaped(line) for line in without_c_style_comments(source).splitlines()]
    for index, line in enumerate(lines):
        # JSX text wraps: "…in Settings ›" on one line, "AI" on the next.
        if _CONTINUES.search(line) and index + 1 < len(lines):
            line = f"{line.rstrip()} {lines[index + 1].strip()}"
        findings.extend(
            Finding(index + 1, written, problem) for written, problem in scan_line(line, menu, code=True, product=True)
        )
    return findings


def is_product_text(name: str) -> bool:
    """Whether a tracked file holds sentences of the product (and is neither a test nor the guide)."""
    path = Path(name)
    if path.suffix not in PRODUCT_SUFFIXES or name.startswith(PRODUCT_SKIPPED_PREFIXES):
        return False
    if _TEST_FOLDERS.intersection(path.parts[:-1]):
        return False
    return not _TEST_NAME.search(path.name)


def tracked_product_files() -> list[Path]:
    """The product source files Git tracks, tests left out."""
    listed = subprocess.check_output(["git", "ls-files", "-z", "--", *PRODUCT_PATHSPECS], cwd=ROOT).decode("utf-8")
    names = sorted(n for n in listed.split("\0") if n)
    return [ROOT / name for name in names if is_product_text(name) and (ROOT / name).is_file()]


def tracked_docs() -> list[Path]:
    """The documentation files Git tracks; an ignored local file never ships."""
    listed = subprocess.check_output(["git", "ls-files", "-z", "--", *DOC_PATHSPECS], cwd=ROOT).decode("utf-8")
    docs = []
    for name in sorted(n for n in listed.split("\0") if n):
        if name.startswith(SKIPPED_PREFIXES):
            continue
        suffix = Path(name).suffix
        if suffix in DOC_SUFFIXES or (name.startswith(EXAMPLE_PREFIXES) and suffix in EXAMPLE_SUFFIXES):
            if (ROOT / name).is_file():
                docs.append(ROOT / name)
    return docs


def main(argv: list[str]) -> int:
    show_all = "--list" in argv
    names = [a for a in argv if not a.startswith("--")]
    menu = load_menu()
    if names:
        files = [Path(n).resolve() for n in names]
    else:
        files = ([] if "--product" in argv else tracked_docs()) + ([] if "--docs" in argv else tracked_product_files())
    paths = 0
    product_files = 0
    failures: list[str] = []
    for file in files:
        try:
            name = file.relative_to(ROOT).as_posix()
        except ValueError:
            name = str(file)
        text = file.read_text(encoding="utf-8", errors="replace")
        if file.suffix in PRODUCT_SUFFIXES:
            # Source code: only the text a person can meet is read.
            product_files += 1
            findings = scan_product_text(text, menu, file.suffix)
        else:
            findings = scan_text(text, menu, markdown=file.suffix == ".md")
        for finding in findings:
            paths += 1
            if finding.problem:
                failures.append(finding.render(name))
            elif show_all:
                print(f"OK  {name}:{finding.line}: {finding.written}")
    for failure in failures:
        print(failure)
    if failures:
        print(
            f"\n{len(failures)} of {paths} menu paths in {len(files)} files are not on screen. "
            f"Write each as {THE_FORM}, with the labels of "
            "frontend/src/components/layout/settingsNav.ts."
        )
        return 1
    held = f"{len(files)} files"
    if product_files:
        held += f" ({len(files) - product_files} of documentation, {product_files} of product text)"
    print(f"Menu paths: {paths} in {held}, all on screen.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
