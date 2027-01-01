"""Issue 1075: the API key and scope refusals say the next step, in words the web app uses.

Three things are held here.

* A key that is wrong, switched off or past its date was told only that
  ("Invalid API key", "API key is inactive", "API key has expired"). Each
  sentence still opens with those words and now ends with what to do. Each is
  written once, in ``app.core.refusal_wording``; the live runner and the guide
  repeat them and are compared with that one copy.
* A scoped key that lacks a scope was told to "Mint a key". The sentences now
  say "Create an API key".
* The MCP server reads the scope's name out of a scope refusal
  (``mcp/backend_errors.py::named_scope``) to write its own next step. Every
  scope sentence the API can answer is passed through that parser, so a
  rewording that hides the scope from it fails here and not in front of a user.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.core import deps, refusal_wording as wording

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
MCP_DIR = REPO / "mcp"
LIVE_RUNNER = REPO / "e2e-runner" / "live"
GUIDE = REPO / "frontend" / "src" / "content" / "guide" / "troubleshooting.md"

#: sentence -> the words it has always opened with, which say what happened.
KEY_SENTENCES = {
    wording.API_KEY_INVALID_DETAIL: "Invalid API key",
    wording.API_KEY_INACTIVE_DETAIL: "API key is inactive",
    wording.API_KEY_EXPIRED_DETAIL: "API key has expired",
}

#: Every scope refusal of ``app.core.deps`` with the scope a key needs to get past it.
SCOPE_SENTENCES = [
    (deps.PROJECT_ADMIN_SCOPE_DETAIL, deps.PROJECT_ADMIN_SCOPE),
    (deps.PROJECT_WRITE_SCOPE_DETAIL, deps.PROJECT_WRITE_SCOPE),
    (deps.PROJECT_READ_SCOPE_DETAIL, deps.PROJECT_READ_SCOPE),
    (deps.AI_SCOPE_DETAIL, deps.AI_SCOPE),
    (deps.INGEST_SCOPE_REQUIRED_DETAIL, deps.STREAM_WRITE_SCOPE),
    *((deps.narrow_write_scope_detail(narrow), narrow) for narrow in deps.NARROW_WRITE_SCOPES),
]

#: Words of the people who build the product, not of the people who use it.
BUILDER_WORDS = ("Mint", "mint ", "Re-mint", "signed-in session)")


@pytest.fixture(scope="module")
def mcp_errors():
    """``mcp/backend_errors.py`` as the MCP server loads it (its folder is not a package)."""
    source = MCP_DIR / "backend_errors.py"
    assert source.is_file(), "the MCP server's refusal wording is not where this test reads it"
    sys.path.insert(0, str(MCP_DIR))
    try:
        spec = importlib.util.spec_from_file_location("_mcp_backend_errors_under_test", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(MCP_DIR))
    return module


# ── The three API key sentences ──────────────────────────────────────────────


@pytest.mark.parametrize(("sentence", "opening"), KEY_SENTENCES.items())
def test_a_refused_key_is_told_what_happened_and_then_what_to_do(sentence, opening):
    assert sentence.startswith(opening + ". "), "the opening words are what clients and the guide know it by"
    next_step = sentence[len(opening) + 2:]
    assert "Admin → Account → My API keys" in next_step, "the next step names the page a key is made on"
    assert "new" in next_step and next_step.endswith(".")
    assert not any(word in sentence for word in BUILDER_WORDS)


def test_the_three_key_sentences_differ_and_fit_in_what_the_mcp_server_repeats(mcp_errors):
    assert len(set(KEY_SENTENCES)) == 3
    for sentence in KEY_SENTENCES:
        assert len(sentence) <= mcp_errors.REASON_SHOWN, "a longer reason is cut short by the MCP server"


def _key(**overrides):
    values = dict(
        id=uuid.uuid4(), user_id=uuid.uuid4(), project_id=uuid.uuid4(), is_active=True, expires_at=None, scopes=[],
    )
    return SimpleNamespace(**{**values, **overrides})


def _db(found):
    result = MagicMock()
    result.scalar_one_or_none.return_value = found
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    return db


_YESTERDAY = datetime.now(timezone.utc) - timedelta(days=1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("found", "sentence"),
    [
        (None, wording.API_KEY_INVALID_DETAIL),
        (_key(is_active=False), wording.API_KEY_INACTIVE_DETAIL),
        (_key(expires_at=_YESTERDAY), wording.API_KEY_EXPIRED_DETAIL),
    ],
)
async def test_both_key_checks_answer_with_the_shared_sentence(found, sentence):
    """The ordinary check and the streaming one each had their own copy of the three texts."""
    with pytest.raises(HTTPException) as ordinary:
        await deps._validate_api_key(_db(found), "raw-key")
    with pytest.raises(HTTPException) as streaming:
        await deps.get_streaming_api_key_context(db=_db(found), x_api_key="raw-key")

    assert (ordinary.value.status_code, ordinary.value.detail) == (401, sentence)
    assert (streaming.value.status_code, streaming.value.detail) == (401, sentence)


def _strings(path: Path) -> list[str]:
    return [
        node.value for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_each_key_sentence_is_written_once_in_the_api():
    """A second copy in a route is how the two checks came to be able to drift apart."""
    for path in sorted((BACKEND / "app").rglob("*.py")):
        if path.name == "refusal_wording.py":
            continue
        for text in _strings(path):
            for opening in KEY_SENTENCES.values():
                assert not text.startswith(opening), f"{path.relative_to(BACKEND)} writes {opening!r} itself"


def _assigned(path: Path, name: str) -> str:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path.name} does not define {name}")


def test_the_live_runner_expects_the_sentence_the_api_answers():
    """The live journeys compare the whole text of a revoked key's refusal, on a deployed server."""
    assert _assigned(LIVE_RUNNER / "conftest.py", "API_KEY_INACTIVE") == wording.API_KEY_INACTIVE_DETAIL

    compared = 0
    for path in sorted(LIVE_RUNNER.glob("test_*.py")):
        source = path.read_text(encoding="utf-8")
        assert '"API key is inactive' not in source, f"{path.name} holds its own copy of the sentence"
        compared += source.count("(401, API_KEY_INACTIVE)")
    assert compared >= 4, "the journeys that revoke a key no longer compare its refusal"


def test_the_guide_names_each_key_refusal_by_its_opening_words():
    page = GUIDE.read_text(encoding="utf-8")
    assert "**Invalid API key**" in page
    assert "**API key is inactive**" in page and "**has expired**" in page


# ── The scope sentences ──────────────────────────────────────────────────────


@pytest.mark.parametrize(("sentence", "scope"), SCOPE_SENTENCES)
def test_a_scope_refusal_says_what_to_do_in_plain_words(sentence, scope):
    assert repr(scope) in sentence
    assert "Create an API key" in sentence, "the next step is to create a key, as the web app's button says"
    assert not any(word in sentence for word in BUILDER_WORDS), sentence


@pytest.mark.parametrize(("sentence", "scope"), SCOPE_SENTENCES)
def test_the_mcp_server_reads_the_needed_scope_out_of_every_scope_refusal(mcp_errors, sentence, scope):
    assert scope in mcp_errors.KNOWN_SCOPES
    assert mcp_errors.named_scope(sentence) == scope

    answer = httpx.Response(403, json={"detail": sentence}, request=httpx.Request("GET", "http://api.invalid/x"))
    shown = mcp_errors.refusal_text(answer, request_id=None, credential=mcp_errors.CONFIGURED_KEY)
    assert f"The API key needs the scope `{scope}`." in shown
    assert len(sentence) <= mcp_errors.REASON_SHOWN, "a longer reason is cut short by the MCP server"


def test_the_scope_list_above_is_every_scope_sentence_of_the_dependencies():
    """A sixth sentence added to ``deps`` must be added above, or it is never shown to the parser."""
    tree = ast.parse((BACKEND / "app" / "core" / "deps.py").read_text(encoding="utf-8"))
    written = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and ("scopes do not include" in node.value or "holds none of the scopes" in node.value)
    ]
    # Four constants, the ingest one and the one ``narrow_write_scope_detail`` builds.
    assert len(written) == 6, [node.lineno for node in written]


def test_the_parser_check_is_not_vacuous(mcp_errors):
    """What the tie above would say about a rewording that names the wrong scope first, or none."""
    assert mcp_errors.named_scope("Create a key with project:admin. It lacks 'project:read' scope.") == "project:admin"
    assert mcp_errors.named_scope("This API key may not write here. Create an API key that may.") is None
