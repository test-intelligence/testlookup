"""Untrusted build inputs use the fetched-change file policy."""

import pytest
from pydantic import ValidationError

from app.services.build_change import BuildReport
from app.services.change_source import MAX_CONTENT, MAX_FILES, MAX_PATCH, MAX_TOTAL
from app.services.redaction_service import redact_text


def report(files, **updates):
    return BuildReport.model_validate(
        {
            "repository": "org/subgroup/repo",
            "number": 12,
            "head_sha": "c" * 40,
            "base_sha": "b" * 40,
            "title": "A small change",
            "base_branch": "main",
            "files": files,
            **updates,
        }
    ).prepare(("private/*",))


def test_server_filters_untrusted_paths_and_binary_data_and_redacts_first():
    raw = "who = 'alice@example.com'"
    files = [
        {"path": name, "patch": raw, "content": raw}
        for name in [
            "private/source.py",
            ".env",
            "a.min.js",
            "source.lock",
            "src/test.py",
        ]
    ] + [{"path": "data", "patch": "a", "content": "a\x00b"}]
    built = report(files)
    assert [item.omitted for item in built.files] == [
        "excluded",
        "excluded",
        "generated",
        "lockfile",
        None,
        "binary",
    ]
    assert built.files[4].patch == built.files[4].content == redact_text(raw)
    assert raw not in built.model_dump_json()
    assert all(
        file.patch is None and file.content is None
        for file in built.files
        if file.omitted
    )


def test_server_enforces_per_file_total_and_count_independent_of_the_sender():
    built = report([{"path": str(i), "patch": "p"} for i in range(MAX_FILES + 1)])
    assert built.files[-1].omitted == "limit" and not built.files[-2].omitted
    sizes = report(
        [
            {"path": "p", "patch": "a" * (MAX_PATCH + 1)},
            {"path": "c", "patch": "x", "content": "b" * (MAX_CONTENT + 1)},
        ]
    )
    assert [f.omitted for f in sizes.files] == ["limit", "limit"]
    data = "a\n" * ((MAX_CONTENT - 2) // 2)
    total = report(
        [
            {"path": str(i), "patch": "p\n", "content": data}
            for i in range(MAX_TOTAL // MAX_CONTENT + 1)
        ]
    )
    assert total.files[-1].omitted == "limit" and not total.files[-2].omitted


@pytest.mark.parametrize(
    "path", ["../src", "/abs", ".git/config", "back\\slash", "a//b", "a\nb"]
)
def test_relative_paths_only(path):
    with pytest.raises(ValidationError):
        report([{"path": path, "patch": "x"}])


def test_ambiguous_identity_and_client_digests_are_rejected():
    with pytest.raises(ValidationError):
        report([{"path": "file", "digest": "d" * 40}])
    with pytest.raises(ValueError):
        report([{"path": "a"}, {"path": "a"}])
    with pytest.raises(ValueError):
        report([], repository="group/../repo")
