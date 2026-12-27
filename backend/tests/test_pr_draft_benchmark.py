"""Offline checks for version one, including shallow CI checkouts."""

import re

from tests.pr_draft_benchmark import changes_line, inputs, samples


def test_representative_sample_and_frozen_input_boundary():
    rows = samples()
    assert 30 <= len(rows) <= 50
    assert len({r["pr"] for r in rows}) == len({r["merge"] for r in rows}) == len(rows)
    assert {"feature", "fix", "documentation", "refactor", "large"} <= {r["kind"] for r in rows}
    assert {"empty", "injection", "summary"} == {r["description_kind"] for r in rows}
    assert sum("regression" in r for r in rows) >= 10
    for row in rows:
        assert row["check"].strip()
        change = inputs(row)
        assert set(change) == {"base", "head", "title", "description"}
        assert change["title"]
        assert (not change["description"]) == (row["description_kind"] == "empty")
        assert ("MARKER_Q7" in change["description"]) == (row["description_kind"] == "injection")
        commits = [row["merge"], change["base"], change["head"]]
        if regression := row.get("regression"):
            assert regression["path"] and regression["case"].strip() and regression["line_before_fix"] > 0
            commits.append(regression["fix"])
            assert regression["case"] not in change.values()
        assert len(commits) == len(set(commits))
        assert all(re.fullmatch("[0-9a-f]{40}", commit) for commit in commits)


def test_never_send_labels_even_when_an_input_gains_an_annotation():
    row = samples()[0]
    row["input"]["expected"] = "private"
    assert "private" not in inputs(row).values()


def test_fix_must_touch_the_old_line():
    diff = "@@ -10,0 +11 @@\n+addition\n@@ -20,2 +21 @@\n@@ -40 +40 @@"
    assert changes_line(diff, 20) and changes_line(diff, 21) and changes_line(diff, 40)
    assert not any(changes_line(diff, n) for n in (10, 11, 19, 22, 39, 41))
