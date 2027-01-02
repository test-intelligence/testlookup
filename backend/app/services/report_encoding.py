"""Decode an uploaded report once, before both the result limit and the parser."""
from __future__ import annotations

import codecs
import re

from app.services.upload_limits import UnreadableReport


_XML_DECLARATION = re.compile(
    rb"""^<\?xml\s+[^?]*?\bencoding\s*=\s*["']([a-zA-Z][\w.-]*)["']"""
)


def decode_report(raw: bytes) -> str:
    """Preserve declared XML characters. Never collapse distinct names into replacement characters."""
    encoding = "utf-8-sig"
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encoding = "utf-32"
    elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    elif raw.startswith(b"<\x00?\x00"):
        encoding = "utf-16-le"
    elif raw.startswith(b"\x00<\x00?"):
        encoding = "utf-16-be"
    elif match := _XML_DECLARATION.match(raw, 0, 1024):
        # Accept character encodings, never transformation codecs selected by
        # an upload. Resolve aliases such as latin1 and windows-1252 first.
        try:
            encoding = codecs.lookup(match[1].decode("ascii")).name
        except LookupError as exc:
            raise UnreadableReport("unknown XML character encoding") from exc
        if not re.fullmatch(
            r"ascii|utf-8|iso8859-\d+|cp125[0-8]|shift_jis|euc_jp|euc_kr|gb2312|gbk|gb18030|big5|koi8-[ru]",
            encoding,
        ):
            raise UnreadableReport("unsupported XML character encoding. Export the report as UTF-8")
    try:
        return raw.decode(encoding)
    except UnicodeError as exc:
        raise UnreadableReport(f"the report is not valid {encoding} text") from exc
