"""Build both email alternatives from the same recipient-filtered digest."""
from html.parser import HTMLParser
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email_report_content import SECTIONS
from app.services.report_distribution_policy import gate_enforced
from app.services.digest_content_service import REPORT_BUILD_FAILED_NOTE, append_digest_html_note, render_digest_html


class _DigestText(HTMLParser):
    """Read our standalone email template in document order, keeping row boundaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "li":
            self.parts.append("\n• ")
        elif tag in {"h2", "h3", "p", "div", "tr", "pre", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th", "span"}:
            self.parts.append(" ")
        elif tag in {"p", "div", "li", "h2", "h3", "pre"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return "\n".join(line for raw in "".join(self.parts).splitlines() if (line := " ".join(raw.split())))


async def compose_digest_email(
    db: AsyncSession, project_id: UUID | None, period: str, digest: dict[str, Any],
    sections: frozenset[str], *, attach_report: bool,
) -> tuple[str, str, list[tuple[str, str, str]] | None]:
    # Aggregate AI conclusions have no single review decision. A project run's
    # approval cannot authorize conclusions from other runs in the period.
    withhold_ai = "ai" in sections and gate_enforced()
    html = render_digest_html(digest, sections=sections - {"ai"} if withhold_ai else sections)
    if withhold_ai:
        html = append_digest_html_note(html, "Aggregate AI analysis is withheld while human review is required.")
    attachments = None
    if attach_report:
        # The standalone analysis export has its own project-wide data loader. It
        # cannot represent a partial selection or narrower saved-view filters.
        scope = digest.get("scope") or {}
        filtered = scope.get("source") == "saved_view" and any(
            scope.get(key) for key in ("release_ids", "suites", "window_days")
        )
        if withhold_ai:
            html = append_digest_html_note(html, "The full analysis attachment contains aggregate AI analysis and is withheld.")
        elif not project_id or not set(SECTIONS).issubset(sections) or filtered:
            html = append_digest_html_note(
                html, "The full analysis attachment is available for whole-project digests with all report sections enabled.",
            )
        else:
            from app.services.analysis_report_service import build_digest_report_attachment

            attachment = await build_digest_report_attachment(db, project_id, period)
            if attachment is None:
                html = append_digest_html_note(html, REPORT_BUILD_FAILED_NOTE)
            else:
                filename, report_html = attachment
                attachments = [(filename, report_html, "text/html")]
    plain = _DigestText()
    plain.feed(html)
    plain.close()
    return html, plain.text(), attachments
