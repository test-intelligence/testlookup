"""
Privacy Enforcement Service — policy-mode wrappers for redaction.

Provides named entry points for each enforcement boundary:
  - persistence (database, MongoDB, cache)
  - logging (structlog, telemetry)
  - LLM (AI prompts, tool inputs)
  - reports (HTML, PDF, email, exports)

All modes delegate to the unified redaction service but provide
clear intent for callers and future policy divergence.

Usage:
    from app.services.privacy_service import sanitize_for_persistence
    clean_text = sanitize_for_persistence(raw_error_message)
"""
from app.services.redaction_service import redact_text, redact_dict


def sanitize_for_persistence(text: str) -> str:
    """Redact PII and secrets before writing to database or cache."""
    if not text:
        return text
    return redact_text(text)


def sanitize_for_logging(text: str) -> str:
    """Redact PII and secrets before emitting to logs."""
    if not text:
        return text
    return redact_text(text)


def sanitize_for_llm(text: str) -> str:
    """Redact PII and secrets before sending to AI models."""
    if not text:
        return text
    return redact_text(text)


def sanitize_for_report(text: str) -> str:
    """Redact PII and secrets before rendering in reports or emails."""
    if not text:
        return text
    return redact_text(text)


#: How much of a value a report cell reads before redacting it. A cell shows a
#: few hundred characters, so this leaves room for text that shrinks a great
#: deal when its secrets are replaced by short markers.
REPORT_CELL_READ_LIMIT = 65_536
#: Shown for a value that is one unbroken run longer than the limit.
REPORT_CELL_TOO_LONG = "[value too long to show]"


def sanitize_cell_for_report(text: str) -> str:
    """Redact one report cell, reading at most :data:`REPORT_CELL_READ_LIMIT` characters of it.

    The renderers redacted the whole value and then kept its first few hundred
    characters. Redaction is pattern matching over text a CI job chose, so one
    megabyte-sized error message in a report cost a megabyte of matching for a
    cell that shows a line of it. The value is cut first. The piece after the
    last whitespace of a cut value is dropped as well: a secret the cut went
    through no longer has the shape the rules look for, and must not be shown
    in part.
    """
    if not text:
        return text
    if len(text) > REPORT_CELL_READ_LIMIT:
        head = text[:REPORT_CELL_READ_LIMIT]
        if not any(ch.isspace() for ch in head):
            # One unbroken run longer than the limit: there is no safe place to cut it.
            return REPORT_CELL_TOO_LONG
        text = head.rsplit(None, 1)[0]
    return redact_text(text)


def sanitize_dict_for_persistence(data: dict | None) -> dict | None:
    """Recursively redact sensitive values before writing to database."""
    return redact_dict(data)
