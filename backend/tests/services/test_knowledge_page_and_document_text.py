"""The text a knowledge source is indexed from: a web page, a PDF, a Word file.

What these functions drop is missing from every answer built on the source; what they keep by mistake (a menu,
a script) is quoted as if it were the requirement. Size limits and address checks have their own regression
tests; here is what is read, and what is said when nothing can be read.
"""
from __future__ import annotations

import io
import uuid
from types import SimpleNamespace

import docx
import httpx
import pytest

from app.services.connectors import url_connector
from app.services.connectors.base import ConnectorFetchError
from app.services.connectors.document_connector import DocumentConnector
from app.services.connectors.url_connector import URLConnector
from tests.integration_world_fakes import Wire

PAGE = "https://docs.acme.test/rules"
PROJECT = uuid.UUID("5f0c2a51-0000-4000-8000-000000000021")

# ── a web page ───────────────────────────────────────────────────────────


@pytest.fixture
def site(monkeypatch):
    """``site.answer`` is what the page's host sends back."""
    world = SimpleNamespace(answer=httpx.Response(200, text=""))
    wire = Wire(lambda _request: world.answer)
    monkeypatch.setattr(url_connector, "is_safe_public_url", lambda _url: (True, ""))
    monkeypatch.setattr(url_connector, "get_public_http_client", wire.client)
    return world


def page(text: str, content_type: str = "text/html; charset=utf-8", status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=text.encode("utf-8"), headers={"content-type": content_type})


async def test_only_the_article_is_indexed_not_its_menus_and_scripts(site):
    site.answer = page("""<html><head><title> Checkout &amp; pay </title><style>.x{color:red}</style></head><body>
        <header>Acme</header><nav>Home | Prices</nav>
        <main><h1>Checkout rules</h1><aside>Ad</aside><script>track()</script>

        <p>A basket holds <b>50</b> items.</p><noscript>Turn on scripts</noscript></main>
        <footer>Imprint</footer></body></html>""")

    content = await URLConnector().fetch_content(PAGE)

    assert content.raw_text.split("\n") == ["Checkout rules", "A basket holds", "50", "items."]
    assert (content.title, content.source_url) == ("Checkout & pay", PAGE)
    assert content.metadata["content_type"] == "text/html"


@pytest.mark.parametrize("body", [
    "<article>older</article><main>the rules</main><p>also here</p>",
    "<p>menu</p><article>the rules</article>",
    '<p>menu</p><div role="main">the rules</div>',
    "<body><p>the rules</p></body>",
    "<p>the rules</p>",
], ids=["main first", "then an article", "then the main role", "then the body", "then everything"])
async def test_the_most_specific_part_of_a_page_is_read(site, body):
    site.answer = page(body)
    assert (await URLConnector().fetch_content(PAGE)).raw_text == "the rules"


@pytest.mark.parametrize(("content_type", "body", "text"), [
    ("text/plain", "if a < b & b < c", "if a < b & b < c"),
    ("text/markdown", "## Limits\n<b>50</b> items", "## Limits\n<b>50</b> items"),
    ("text/plain", "<!doctype html><HTML><body>sent as text</body></HTML>", "sent as text"),
    ("application/json", '{"max": 50}', '```json\n{"max": 50}\n```'),
    ("application/xhtml+xml", "<p>fifty items</p>", "fifty items"),
    ("text/csv", "item,limit\n" * 10 + "note,<b>new</b>", "item,limit\n" * 10 + "note,<b>new</b>"),
], ids=["text", "markdown", "a page sent as text", "JSON", "other markup", "other text"])
async def test_each_kind_of_file_is_read_its_own_way(site, content_type, body, text):
    site.answer = page(body, content_type)

    content = await URLConnector().fetch_content(PAGE + "/" + "x" * 90)

    assert content.raw_text == text
    assert content.title == (PAGE + "/" + "x" * 90)[:80], "without a page title the address names the source"


async def test_a_long_json_file_is_cut_inside_its_fence(site):
    site.answer = page("1" * 50_001, "application/json")
    assert (await URLConnector().fetch_content(PAGE)).raw_text == "```json\n" + "1" * 50_000 + "\n```"


@pytest.mark.parametrize(("status", "said", "again"), [
    (401, r"Access denied to URL \(401\)", False),
    (403, r"Access denied to URL \(403\)", False),
    (404, r"URL not found \(404\)", False),
    (410, "HTTP error 410", False),
    (429, "HTTP error 429", True),
    (503, "HTTP error 503", True),
])
async def test_an_error_page_is_never_indexed(site, status, said, again):
    """The body of an error page is text too. Only an error that can pass is worth another try."""
    site.answer = page("<main>Please sign in</main>", status=status)

    with pytest.raises(ConnectorFetchError, match=said) as refused:
        await URLConnector().fetch_content(PAGE)
    assert refused.value.retryable is again


async def test_a_page_of_menus_only_is_refused_not_indexed_empty(site):
    site.answer = page("<body><nav>Home</nav><script>render()</script></body>")
    with pytest.raises(ConnectorFetchError, match="No text content extracted"):
        await URLConnector().fetch_content(PAGE)


@pytest.mark.parametrize(("error", "said"), [
    (httpx.ConnectError("no route"), "Failed to fetch URL"), (httpx.ReadTimeout("slow"), "Timeout fetching URL")])
async def test_a_host_that_cannot_be_reached_is_tried_again(monkeypatch, site, error, said):
    def lost(_request):
        raise error

    monkeypatch.setattr(url_connector, "get_public_http_client", Wire(lost).client)
    with pytest.raises(ConnectorFetchError, match=said) as failed:
        await URLConnector().fetch_content(PAGE)
    assert failed.value.retryable is True


async def test_a_page_that_has_moved_is_followed_five_times_and_no_further(monkeypatch, site):
    moves: list[str] = []

    def answer(request):
        if not moves:
            return page("the rules", "text/plain")
        return httpx.Response(302, headers={"location": moves.pop(0)})

    wire = Wire(answer)
    monkeypatch.setattr(url_connector, "get_public_http_client", wire.client)
    five = [f"/rules/{n}" for n in range(1, 6)]

    moves[:] = five
    found = await URLConnector().fetch_content(PAGE)
    assert (found.raw_text, found.source_url) == ("the rules", PAGE)
    assert [request.url.path for request in wire.requests] == ["/rules", *five]

    moves[:] = [*five, "/rules/6"]
    with pytest.raises(ConnectorFetchError, match="Too many redirects") as refused:
        await URLConnector().fetch_content(PAGE)
    assert refused.value.retryable is False and len(wire.requests) == 12


# ── an uploaded document ─────────────────────────────────────────────────


def pdf(*pages: str) -> bytes:
    """A small real PDF, one line of text on each page ('' is a page without text, such as a scan)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        drawn = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET" if text else ""
        objects.append(f"<< /Length {len(drawn)} >>\nstream\n{drawn}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents {len(objects)} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, table = b"%PDF-1.4\n", "0000000000 65535 f \n"
    for number, body in enumerate(objects, 1):
        table += f"{len(out):010d} 00000 n \n"
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    return out + (f"xref\n0 {len(objects) + 1}\n{table}trailer << /Size {len(objects) + 1} /Root 1 0 R >>\n"
                  f"startxref\n{len(out)}\n%%EOF").encode("latin-1")


def word(build) -> bytes:
    document, stored = docx.Document(), io.BytesIO()
    build(document)
    document.save(stored)
    return stored.getvalue()


@pytest.fixture
def read(monkeypatch):
    """``await read(name, bytes)`` reads an uploaded file of the project from the document store."""
    async def fetch(name: str, stored: bytes):
        async def head_object(**_where):
            return SimpleNamespace(size=len(stored))

        async def get_object_content(**_where):
            return stored

        store = SimpleNamespace(head_object=head_object, get_object_content=get_object_content)
        monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: store)
        return await DocumentConnector().fetch_content(f"{PROJECT}/{name}", project_id=PROJECT)

    return fetch


async def test_a_pdf_keeps_its_page_numbers_past_an_empty_page(read):
    content = await read("Rules.PDF", pdf("Sign in twice", "", "Refund in 14 days"))

    assert content.raw_text == "--- Page 1 ---\nSign in twice\n\n--- Page 3 ---\nRefund in 14 days"
    assert (content.title, content.metadata["file_type"]) == ("Document: Rules.PDF", "pdf")


async def test_a_word_file_is_read_in_its_own_order(read):
    def build(document):
        document.add_heading("Checkout", 1)
        document.add_paragraph("Before the table.")
        document.add_paragraph("   ")
        table = document.add_table(rows=2, cols=2)
        for cell, text in zip(table._cells, ["Item", " Limit ", "Basket", "50"]):
            cell.text = text
        document.add_heading("Refunds", 2)
        document.add_heading("Partial", 3)
        document.add_paragraph("Within 14 days", style="List Bullet")

    content = await read("rules.docx", word(build))

    assert content.raw_text.split("\n\n") == [
        "# Checkout", "Before the table.", "| Item | Limit |\n| Basket | 50 |",
        "## Refunds", "### Partial", "- Within 14 days",
    ]


@pytest.mark.parametrize(("name", "stored", "said"), [
    ("scan.pdf", pdf("", ""), "No text content extracted from scan.pdf"),
    ("half.pdf", b"%PDF-1.4\nnothing else", "failed to parse PDF"),
    ("sheet.xlsx", b"any", r"Unsupported file type: \.xlsx"),
    ("README", b"any", r"Unsupported file type: \.$"),
], ids=["a scan", "a damaged PDF", "another program's file", "no extension"])
async def test_a_file_that_cannot_be_read_says_why_and_is_not_tried_again(read, name, stored, said):
    with pytest.raises(ConnectorFetchError, match=said) as refused:
        await read(name, stored)
    assert refused.value.retryable is False


async def test_a_zip_that_is_no_word_file_is_refused(read):
    import zipfile

    stored = io.BytesIO()
    with zipfile.ZipFile(stored, "w") as archive:
        archive.writestr("notes.txt", "hello")
    with pytest.raises(ConnectorFetchError, match="Text extraction failed for notes.docx") as refused:
        await read("notes.docx", stored.getvalue())
    assert refused.value.retryable is False


async def test_an_old_text_file_is_still_readable(read):
    assert (await read("regeln.txt", "Größe: 50".encode("latin-1"))).raw_text == "Größe: 50"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: _extract_plaintext decodes with 'utf-8' first, which accepts a byte order mark, so the "
    "'utf-8-sig' step never runs and the mark stays in front of the first heading"))
async def test_the_mark_windows_editors_put_first_is_not_part_of_the_text(read):
    """With it in front, ``## Limits`` is no heading to the chunker and the rules under it lose their title."""
    assert (await read("limits.md", "## Limits\n50 items".encode("utf-8-sig"))).raw_text == "## Limits\n50 items"
