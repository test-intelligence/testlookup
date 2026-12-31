#!/usr/bin/env python3
"""Check that every Admin menu path in the docs names something that is on screen.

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

Usage::

    python scripts/check_doc_menu_paths.py            # check the tracked docs
    python scripts/check_doc_menu_paths.py --list     # also print every path found
    python scripts/check_doc_menu_paths.py FILE...    # check these files only
"""

from __future__ import annotations

import re
import subprocess
import sys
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


def _judge(root: str, entries: list[str], menu: Menu) -> str | None:
    """Why this path is not on screen, or None when it is."""
    if root != menu.admin:
        return f"starts at {root}, which is not a menu (the sidebar item is {menu.admin}){_suggest(entries, menu)}"
    if not entries:
        return None
    first = entries[0]
    if first not in menu.groups:
        if first in menu.items:
            return f"leaves out the group{_suggest([first], menu)}"
        return f"names \"{first}\", which is not a group under {menu.admin}{_suggest(entries, menu)}"
    if len(entries) == 1:
        return None
    second = entries[1]
    if second not in menu.groups[first]:
        if second in menu.items:
            return f"puts \"{second}\" in the wrong group{_suggest([second], menu)}"
        return (
            f"names \"{second}\", which is not an item of {first} "
            f"(its items: {', '.join(menu.groups[first])})"
        )
    return None


def scan_line(text: str, menu: Menu) -> list[tuple[str, str | None]]:
    """Every menu path on one line, as (path as written, problem or None)."""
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
        label = _leading_label(following, list(menu.groups) + list(menu.items))
        written = f"Settings, {label or following}"
        found.append((written, f"is a menu path in another form{_suggest([label or following], menu)}"))
    plain = _plain(text)
    for match in ARROW_START.finditer(plain):
        root = match.group(1)
        if MID_CHAIN.search(plain[: match.start()]):
            continue
        entries, used = _read_chain(plain[match.end() :], menu)
        written = plain[match.start() : match.end() + used].strip()
        if root != menu.admin and entries and entries[0].startswith(tuple(OTHER_PRODUCT_FIRST)):
            continue
        found.append((written, _judge(root, entries, menu)))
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
    files = [Path(n).resolve() for n in names] if names else tracked_docs()
    paths = 0
    failures: list[str] = []
    for file in files:
        try:
            name = str(file.relative_to(ROOT))
        except ValueError:
            name = str(file)
        text = file.read_text(encoding="utf-8", errors="replace")
        for finding in scan_text(text, menu, markdown=file.suffix == ".md"):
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
    print(f"Menu paths: {paths} in {len(files)} files, all on screen.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
