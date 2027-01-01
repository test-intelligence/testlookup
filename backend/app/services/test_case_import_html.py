"""The rich text of another tool's export as the plain text a test case holds (TM-1 I5).

Some tools keep a field as HTML: a line break is ``<br/>``, a list is ``<ul>``
and a character is ``&amp;``. A test case here holds text, so the markup is
read for what it says: a line for each block and each list item, the cells of
a table row side by side, a link with its address after it. A picture cannot
come along (the file has only its address, on the other tool's server), so the
reader says that there was one.

Only the elements of HTML are markup. Anything else in angle brackets, such as
``<username>`` in a step, is text and stays as it was written.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Optional

#: A text longer than this is given back as it is: no cell that long is imported, and it is not worth reading.
MAX_CHARS = 200_000

#: Each starts a line of its own, and ends it.
_BLOCKS = frozenset({
    "p", "div", "ul", "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "pre", "blockquote", "section", "article", "header", "footer", "hr", "dl", "dt", "dd", "caption", "figure",
})
_CELLS = frozenset({"td", "th"})
#: Said in the text, and no more than that.
_INLINE = frozenset({
    "span", "strong", "b", "em", "i", "u", "s", "strike", "del", "ins", "sub", "sup", "code", "font", "small", "big",
    "mark", "abbr", "cite", "q", "kbd", "samp", "var", "tt", "label", "colgroup", "col", "center", "nobr", "wbr",
    "html", "body", "head",
})
#: What is inside is not text of the field at all.
_DROPPED = frozenset({"script", "style", "title"})
_PICTURES = frozenset({"img", "picture", "svg", "video", "audio", "object", "embed", "iframe", "canvas"})
_KNOWN = _BLOCKS | _CELLS | _INLINE | _DROPPED | _PICTURES | {"a", "br"}
_SPACES = re.compile(r"[ \t\xa0\u200b]+")
_LOOKS_LIKE_MARKUP = re.compile(r"<[a-zA-Z/!]|&[a-zA-Z#]")
#: With one of these, the text's lines are made by its markup; without, by the line breaks it was written with.
_MAKES_LINES = re.compile(r"<(?:br|p|div|li|ul|ol|table|tr|h[1-6]|pre|blockquote)\b", re.IGNORECASE)


class _Text(HTMLParser):
    def __init__(self, *, lines_as_written: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.lines_as_written = lines_as_written
        self.pictures = False
        self._dropped = 0                                  # how many dropped elements are open
        self._links: list[tuple[Optional[str], int]] = []  # each open link: its address, and where its text starts
        self._lists: list[list[int]] = []                  # each open list: [the next number], or [0] for bullets
        self._preformatted = 0

    # ── what the text is made of ──

    def _line(self) -> None:
        if self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")

    def _write(self, text: str) -> None:
        if not self._dropped and text:
            self.parts.append(text)

    def handle_data(self, data: str) -> None:
        if self._preformatted or self.lines_as_written:
            self._write(data.replace("\r\n", "\n").replace("\r", "\n"))
            return
        # In HTML a line break is a space, and several spaces are one: also across the end of an element.
        text = _SPACES.sub(" ", data.replace("\r", " ").replace("\n", " "))
        if not self.parts or self.parts[-1].endswith(("\n", " ")):
            text = text.lstrip(" ")
        self._write(text)

    # ── the elements ──

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag not in _KNOWN:
            self._write(self.get_starttag_text() or "")    # not HTML: the words somebody wrote
            return
        if tag in _DROPPED:
            self._dropped += 1
        elif tag in _PICTURES:
            self.pictures = True
            if tag not in ("img", "embed"):
                self._dropped += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "a":
            self._links.append((dict(attrs).get("href"), len(self.parts)))
        elif tag in _CELLS:
            if self.parts and self.parts[-1] != "\n":
                self._write(" | ")
        elif tag in _BLOCKS:
            self._line()
            if tag == "ol":
                self._lists.append([1])
            elif tag == "ul":
                self._lists.append([0])
            elif tag == "li":
                numbered = self._lists[-1] if self._lists else [0]
                self._write(f"{numbered[0]}. " if numbered[0] else "- ")
                numbered[0] += 1 if numbered[0] else 0
            elif tag == "pre":
                self._preformatted += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in _KNOWN and tag not in ("br", "img", "embed", "hr", "wbr", "col"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag not in _KNOWN:
            self._write(f"</{tag}>")
            return
        if tag in _DROPPED or (tag in _PICTURES and tag not in ("img", "embed")):
            self._dropped = max(0, self._dropped - 1)
        elif tag == "a" and self._links:
            address, start = self._links.pop()
            said = "".join(self.parts[start:]).strip()
            if address and address.strip() and address.strip() != said and not address.startswith(("#", "javascript:")):
                self._write(f" ({address.strip()})" if said else address.strip())
        elif tag in _BLOCKS:
            if tag in ("ol", "ul") and self._lists:
                self._lists.pop()
            elif tag == "pre":
                self._preformatted = max(0, self._preformatted - 1)
            self._line()


def _tidy(text: str) -> str:
    """Lines without the spaces around them, and never more than one empty line between two of them."""
    lines: list[str] = []
    for line in (one.strip(" \t\xa0") for one in text.split("\n")):
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip("\n")


def text_of(written: str) -> tuple[str, bool]:
    """``(the text, whether a picture was left out)`` of a field that a tool keeps as HTML.

    A text with no markup in it is given back as it is, and so is one that is
    too long to be a cell. A text whose markup makes no line (a bold word, an
    ``&amp;``) keeps the lines it was written with."""
    if len(written) > MAX_CHARS or not _LOOKS_LIKE_MARKUP.search(written):
        return written, False
    reader = _Text(lines_as_written=_MAKES_LINES.search(written) is None)
    reader.feed(written)
    reader.close()
    return _tidy("".join(reader.parts)), reader.pictures
