"""Every alert names a runbook that exists.

Before this, 4 of the 59 rules in ``testlookup-alerts.yml`` carried a
``runbook_url``; 14 named a page only inside their description, and 41 named
nothing. The person paged got a threshold and no next step.

The checks are offline: a link is good when the file it names is tracked in
this repository and, where it names a section, that section's heading exists.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
MONITORING = REPO_ROOT / "infra" / "monitoring"
RULE_FILES = (
    MONITORING / "prometheus-rules" / "testlookup-alerts.yml",
    MONITORING / "objectives" / "api-slos.yml",
    MONITORING / "otel-collector" / "telemetry-rules.yml",
)
FIXTURES = MONITORING / "tests"
RUNBOOKS = REPO_ROOT / "docs" / "operations" / "alert-runbooks.md"
BLOB_MAIN = "https://github.com/test-intelligence/testlookup/blob/main/"

pytestmark = pytest.mark.skipif(
    not RULE_FILES[0].exists(), reason="infra/ not present (backend-only checkout)"
)


def _alerts() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for path in RULE_FILES:
        for group in yaml.safe_load(path.read_text(encoding="utf-8"))["groups"]:
            for rule in group["rules"]:
                if "alert" in rule:
                    assert rule["alert"] not in found, f"{rule['alert']} is defined twice"
                    found[rule["alert"]] = rule
    return found


def _anchor(heading: str) -> str:
    """GitHub's heading anchor for the plain headings this page uses."""
    return re.sub(r"[^a-z0-9 -]", "", heading.strip().lower()).replace(" ", "-")


def _anchors(markdown: Path) -> set[str]:
    return {
        _anchor(match.group(1))
        for match in re.finditer(r"^#{1,6} (.+)$", markdown.read_text(encoding="utf-8"), re.M)
    }


def _split(url: str) -> tuple[Path, str]:
    path, _, fragment = url.removeprefix(BLOB_MAIN).partition("#")
    return REPO_ROOT / path, fragment


def test_the_rule_files_still_hold_the_alerts() -> None:
    # A parse that finds nothing would make every check below pass.
    assert len(_alerts()) >= 65


@pytest.mark.parametrize("name", sorted(_alerts()) if RULE_FILES[0].exists() else [])
def test_the_alert_links_to_a_runbook_that_exists(name: str) -> None:
    url = _alerts()[name].get("annotations", {}).get("runbook_url")
    assert url, f"{name} has no runbook_url annotation"
    assert url.startswith(BLOB_MAIN), f"{name}: {url} is not a page of this repository"
    path, fragment = _split(url)
    assert path.is_file(), f"{name}: {path.relative_to(REPO_ROOT)} does not exist"
    if fragment:
        assert fragment in _anchors(path), f"{name}: no heading for #{fragment} in {path.name}"


def test_a_shared_page_names_each_alert_that_links_to_it() -> None:
    """A link to a whole page is only a runbook if the page mentions the alert."""
    unnamed = []
    for name, rule in _alerts().items():
        path, fragment = _split(rule["annotations"]["runbook_url"])
        if fragment or path.name in {"api-objectives.md", "README.md", "durable-telemetry.md"}:
            continue
        if name not in path.read_text(encoding="utf-8"):
            unnamed.append(f"{name} -> {path.name}")
    assert not unnamed, unnamed


def test_the_runbook_page_has_one_section_per_linked_alert_and_no_other() -> None:
    linked = {
        fragment
        for rule in _alerts().values()
        for path, fragment in [_split(rule["annotations"]["runbook_url"])]
        if path == RUNBOOKS
    }
    assert len(linked) >= 30
    sections = {a for a in _anchors(RUNBOOKS) if a.startswith("testlookup")}
    assert sections == linked, (sorted(sections - linked), sorted(linked - sections))


def test_the_runbook_page_lists_every_alert_documented_elsewhere() -> None:
    text = RUNBOOKS.read_text(encoding="utf-8")
    table = text[text.index("## Alerts documented elsewhere"):]
    main = yaml.safe_load(RULE_FILES[0].read_text(encoding="utf-8"))["groups"]
    elsewhere = {
        rule["alert"]
        for group in main
        for rule in group["rules"]
        if "alert" in rule and _split(rule["annotations"]["runbook_url"])[0] != RUNBOOKS
    }
    missing = sorted(name for name in elsewhere if f"`{name}`" not in table)
    assert not missing, missing
    for target in re.findall(r"\]\(([^)#]+)\)", text):
        assert (RUNBOOKS.parent / target).resolve().is_file(), f"dead link: {target}"


def test_rule_fixtures_expect_the_same_link() -> None:
    """promtool compares every annotation, so a fixture without it fails in CI."""
    alerts, checked = _alerts(), 0
    for fixture in sorted(FIXTURES.glob("*.yml")):
        for case in yaml.safe_load(fixture.read_text(encoding="utf-8")).get("tests", []):
            for check in case.get("alert_rule_test", []):
                for expected in check.get("exp_alerts") or []:
                    annotations = expected.get("exp_annotations")
                    if annotations is None or check["alertname"] not in alerts:
                        continue
                    want = alerts[check["alertname"]]["annotations"]["runbook_url"]
                    assert annotations.get("runbook_url") == want, (fixture.name, check["alertname"])
                    checked += 1
    assert checked >= 20
