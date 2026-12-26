"""Advisory Git signals must never turn a missing read into evidence of a person."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import pr_authorship as labels
from app.services.change_source import Change, FetchedChange

HEAD = "a" * 40


def fetched(login="Dev", kind="user", provider="github", **kwargs):
    return FetchedChange(
        change=Change(
            provider=provider,
            repository="team/app",
            number=9,
            head_sha=HEAD,
            base_sha="b" * 40,
            base_branch="main",
            title="Change",
            author_login=login,
            account_type=kind,
            url="" if provider == "ci" else "https://github.com/team/app/pull/9",
            is_fork=False,
            state="open",
        ),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "topic\r\n\r\nCo-authored-by: GitHub Copilot <a@example.org>\r\nSigned-off-by: A",
            True,
        ),
        ("topic\n\nGenerated-by: OpenAI Codex", True),
        ("topic\n\nAssisted-by: Claude Code", True),
        ("topic\n\nAuthored-by: Cursor", True),
        ("Co-authored-by: Codex", False),
        ("topic\n\nCo-authored-by: Codex\n\nnormal text", False),
        ("topic\n\nCo-authored-by: Codexx", False),
        ("topic\n\nHere's an example\nCo-authored-by: Codex", False),
        ("x" * 65537, None),
        ("", None),
        (None, None),
    ],
)
def test_terminal_credit_requires_exact_head(message, expected):
    raw = {"sha": HEAD, "message": message}
    assert labels.trailer(raw, HEAD, "sha") is expected
    assert labels.trailer(raw, "b" * 40, "sha") is None


def test_ranking_and_unknown_cases():
    def result(*args, **kwargs):
        return labels.classify(fetched(*args, **kwargs), ["robot"])

    assert result("Robot", head_branch="codex/fix") == ("agent", "project")
    for provider in ("bitbucket_dc", "bitbucket_cloud"):
        assert result("Robot", provider=provider) == ("agent", "project")
        assert result(provider=provider, agent_trailer=True) == ("agent", "trailer")
    assert result("Robot[bot]") == ("agent", "bot")
    assert result(kind="bot", provider="gitlab") == ("agent", "bot")
    assert result(agent_trailer=True, head_branch="copilot/docs") == (
        "agent",
        "trailer",
    )
    assert result(head_branch="codex/fix") == ("agent", "branch")
    assert result(head_branch="user/codex/fix") == ("unknown", "insufficient")
    assert result(agent_trailer=False) == ("person", "user")
    assert result(kind="unknown", agent_trailer=False) == ("unknown", "insufficient")
    assert result("", agent_trailer=False) == ("unknown", "insufficient")
    assert result("robot", provider="ci", agent_trailer=True) == (
        "unknown",
        "insufficient",
    )


@pytest.mark.asyncio
async def test_bounded_optional_lookup_keeps_source_and_side_channels_out_of_payload():
    lookup = AsyncMock(side_effect=[TimeoutError, True])
    reader = SimpleNamespace(agent_credit=lookup)
    assert (await labels.with_credit(reader, fetched(kind="bot"))).agent_trailer is None
    lookup.assert_not_called()
    initial = fetched(head_branch="branch")
    assert await labels.with_credit(reader, initial) is initial
    enriched = await labels.with_credit(reader, initial)
    assert enriched.agent_trailer is True
    assert enriched.model_dump() == initial.model_dump()
    assert "account_type" not in enriched.model_dump()["change"]
    lookup.assert_awaited_with("team/app", HEAD)
