"""Plain-text source links and bounded context omissions."""

import json
from types import SimpleNamespace

import pytest

from app.services import pr_draft_review as review
from app.services.pr_draft_context import Omission
from app.services.pr_draft_persistence import file_gaps, manifest_digest


@pytest.mark.parametrize(
    "url",
    [
        "https://user:token@github.com/acme/demo/pull/9",
        "javascript:alert(1)",
        "https://github.com/acme/other/pull/9",
        "https://github.com/acme/demo/pull/19",
        "https://github.com/acme/demo/pull/9?secret=1",
    ],
)
def test_invalid_repository_link_is_not_returned(url):
    assert (
        review._root(
            SimpleNamespace(
                provider="github", url=url, repository="acme/demo", number=9
            )
        )
        is None
    )


def test_escaped_file_and_line_links_preserve_commit_for_enterprise():
    root = review._root(
        SimpleNamespace(
            provider="github",
            url="https://code.example.org:8443/ACME/Demo/pull/9",
            repository="acme/demo",
            number=9,
        )
    )
    assert root == "https://code.example.org:8443/acme/demo"
    sha = "a" * 40
    row = SimpleNamespace(
        kind="function",
        side="head",
        source="app/file #1?.py",
        commit_sha=sha,
        first_line=5,
        last_line=7,
    )
    assert (
        review._citation_url(root, row)
        == f"{root}/blob/{sha}/app/file%20%231%3F.py#L5-L7"
    )
    row.source = "../go"
    assert review._citation_url(root, row) == f"{root}/commit/{sha}"
    row.commit_sha = "main"
    assert review._citation_url(root, row) is None


def test_context_limit_does_not_copy_file_names_into_permanent_batch_config():
    row = SimpleNamespace(
        base_sha="d" * 40,
        files=[{"path": "app/cart.py"}],
        omitted_files=[{"count": 44, "omitted": "provider_limit"}],
    )
    context = SimpleNamespace(
        omitted=(
            Omission("app/cart.py", "context limit"),
            Omission("QA-7", "ticket unavailable"),
        )
    )
    config = {"manifest": manifest_digest(row), "file_gaps": file_gaps(row, context)}
    assert "cart.py" not in json.dumps(config) and "QA-7" not in json.dumps(config)
    gaps, total, available = review._omissions(row, config, 0)
    assert total == 2 and available
    assert gaps[0].count == 44
    assert gaps[1].path == "app/cart.py" and gaps[1].reason == "context limit"
    row.base_sha = "f" * 40
    assert review._omissions(row, config, 0) == ([], 0, False)
