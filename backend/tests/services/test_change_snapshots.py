"""The provider boundary and the public snapshot transition table."""

from itertools import product

import pytest
from pydantic import ValidationError

from app.services.change_snapshots import next_state
from app.services.change_source import Change, ChangedFile, FetchedChange

DATA = dict(
    provider="github",
    repository="Example/Repo",
    number=4,
    head_sha="a" * 40,
    base_sha="b" * 40,
    base_branch="main",
    title="A change",
    is_fork=False,
    url="https://github.com/Example/Repo/pull/4",
    state="open",
)


@pytest.mark.parametrize(
    "invalid",
    [
        {"repository": "org/.."},
        {"repository": "org/a/b"},
        {"number": 0},
        {"number": True},
        {"url": "https://me:secret@host.org/foo"},
        {"url": "javascript:alert(1)"},
        {"url": "https://example.org/?key=secret"},
        {"state": "closed"},
        {"closed_at": "2026-01-01T00:00:00Z"},
        {"state": "merged", "closed_at": "2026-01-01T00:00:00"},
        {"head_sha": "latest"},
        {"merge_sha": "b" * 40},
        {"base_sha": "abcdef"},
        {"unexpected": True},
    ],
)
def test_provider_refuses_ambiguous_input(invalid):
    with pytest.raises(ValidationError):
        Change(**(DATA | invalid))


def test_ephemeral_fields_do_not_survive_serialization_or_repr():
    result = FetchedChange(
        change=Change(**DATA),
        description="private intro",
        files=(ChangedFile(path="api.py", patch="private patch", content="private module"),),
    )
    assert result.change.repository == "example/repo"
    assert "private" not in repr(result)
    assert "private" not in result.model_dump_json()
    with pytest.raises(ValidationError):
        result.change.state = "closed"


def test_worker_transitions_and_manual_retries_are_disjoint():
    regular = {
        ("received", "fetching"),
        ("received", "skipped"),
        ("fetching", "ready"),
        ("fetching", "failed"),
        ("ready", "generating"),
        ("generating", "drafted"),
        ("generating", "no_tests"),
        ("generating", "failed"),
    }
    retry = {("failed", "received"), ("skipped", "received"), ("drafted", "ready"), ("no_tests", "ready")}
    states = {s for pair in regular | retry for s in pair} | {"superseded", "unknown"}
    for current, target, manual in product(states, states, [True, False]):
        if (current, target) in (retry if manual else regular):
            assert next_state(current, target, manual=manual) == target
        else:
            with pytest.raises(ValueError):
                next_state(current, target, manual=manual)
