"""client/README.md names every setting the Python reporter reads, and its one
"Setting names" table matches what the other reporters' sources read.

The review behind issue 996 found two tables with two sets of names in the
Java guide and settings the Python table did not list. A name the code reads
and the README does not list (or the reverse) fails here.
"""
from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

import testlookup_reporter as tr
from sdk_wire import FAKE_KEY, run_pytest_session

CLIENT = Path(__file__).resolve().parents[1]
README = (CLIENT / "README.md").read_text(encoding="utf-8")

#: The other reporters' setting loaders, as the table's "all four" claims need them.
LOADERS = {
    "JS": CLIENT / "js" / "src" / "config-loader.ts",
    "Java": CLIENT / "java" / "src" / "main" / "java" / "io" / "testlookup" / "ConfigLoader.java",
    "Go": CLIENT / "go" / "testlookup" / "config_loader.go",
}
#: Row -> (recommended variable, properties key, YAML key) for the settings that exist.
ROWS = {
    "Server address": ("TESTLOOKUP_ENDPOINT", "testlookup.endpoint", "server.url"),
    "API key": ("TESTLOOKUP_API_KEY", "testlookup.api.key", "auth.api_key"),
    "Token (JWT)": ("TESTLOOKUP_TOKEN", "testlookup.token", "auth.token"),
    "Project": ("TESTLOOKUP_PROJECT", "testlookup.project", "project.id"),
    "Build": ("TESTLOOKUP_BUILD", "testlookup.build", "ci.build_number"),
    "Branch": ("TESTLOOKUP_BRANCH", "testlookup.branch", "ci.branch"),
    "Commit": ("TESTLOOKUP_COMMIT", "testlookup.commit", "ci.commit_hash"),
}
#: Older names the table says every reporter still accepts.
OLDER_EVERYWHERE = ("TESTLOOKUP_URL", "testlookup.url", "TESTLOOKUP_PROJECT_ID", "testlookup.api_key")


def _table() -> dict[str, list[str]]:
    section = README.split("## Setting names", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    cells = [[cell.strip() for cell in row.strip("|").split("|")] for row in rows]
    return {row[0]: row[1:] for row in cells[1:]}  # the first row is the heading


def test_there_is_one_setting_names_table_with_a_row_per_setting():
    assert README.count("## Setting names") == 1
    table = _table()

    assert list(table)[:7] == list(ROWS)
    assert [name.split(" (")[0] for name in list(table)[7:]] == ["Environment", "Enabled"]
    for name, (variable, key, yaml_key) in ROWS.items():
        assert table[name][:3] == [f"`{variable}`", f"`{key}`", f"`{yaml_key}`"], name
    for name in list(table)[7:]:
        assert table[name][:4] == ["none"] * 4, "no reporter has this setting; the table says so"


@pytest.mark.parametrize("row", ROWS)
def test_each_recommended_name_is_what_the_python_reporter_reads(row):
    variable, key, yaml_key = ROWS[row]

    assert ".".join(tr.ConfigLoader.ENV_MAP[variable]) == yaml_key
    assert ".".join(tr.ConfigLoader.CANONICAL_MAP[key]) == yaml_key


@pytest.mark.parametrize("reporter", LOADERS)
def test_each_name_in_the_table_is_in_the_other_reporters_loaders(reporter):
    source = LOADERS[reporter].read_text(encoding="utf-8")
    names = [name for variable, key, _ in ROWS.values() for name in (variable, key)]

    missing = [name for name in names + list(OLDER_EVERYWHERE) if name not in source]

    assert missing == []
    assert "testlookup.apiKey" in source, "JS, Java and Go accept this spelling"
    assert "testlookup.apiKey" not in tr.ConfigLoader.CANONICAL_MAP, "the table says Python does not"


def test_no_reporter_has_an_environment_or_enabled_setting():
    for path in list(LOADERS.values()) + [CLIENT / "testlookup_reporter.py"]:
        source = path.read_text(encoding="utf-8")
        assert not re.search(r"TESTLOOKUP_(ENABLED?|ENV|ENVIRONMENT|DISABLED?)\b", source), path.name
        assert not re.search(r"testlookup\.(enabled?|env|environment|disabled?)\b", source), path.name


def test_the_readme_lists_everything_the_python_reporter_reads():
    names = list(tr.known_env_names()) + list(tr.ConfigLoader.CANONICAL_MAP)
    names += sorted(tr.ConfigLoader.known_yaml_paths()) + list(tr.PYTEST_FLAGS)

    assert [name for name in names if f"`{name}`" not in README and f"`{name}=" not in README] == []
    assert "[pytest]\ntestlookup_strict = true" in README, "the ini option"


def test_the_python_keys_table_has_a_row_for_each_key_and_variable():
    """Each name is in the table itself, not only in the text around it."""
    table = README.split("**Keys and variables**", 1)[1].split("\n\nThe YAML file", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("| ")][1:]
    keys = " ".join(row.split("|")[1] for row in rows)
    variables = " ".join(row.split("|")[2] for row in rows)

    assert [key for key in tr.ConfigLoader.CANONICAL_MAP if f"`{key}`" not in keys] == []
    assert [name for name in tr.known_env_names() if f"`{name}`" not in variables] == []


def test_the_readme_names_no_python_setting_that_does_not_exist():
    python_part = README.split("\n## Python\n", 1)[1].split("\n## Downloading reporters", 1)[0]
    mentioned = set(re.findall(r"TESTLOOKUP_[A-Z0-9_]+[A-Z0-9]", python_part))
    keys = set(re.findall(r"`(testlookup\.[a-z_.]+)[`=]", python_part)) - {
        "testlookup.properties", "testlookup.yaml", "testlookup.yaml.example",
    }
    not_settings = set(tr.OTHER_TOOL_ENV_NAMES) | {"TESTLOOKUP_APIKEY", "TESTLOOKUP_CI", "TESTLOOKUP_MCP"}

    assert mentioned - set(tr.known_env_names()) - not_settings == set()
    assert keys - set(tr.ConfigLoader.CANONICAL_MAP) == set()


@pytest.mark.parametrize("guide", ["java", "js", "go"])
def test_each_reporter_guide_points_to_the_one_table(guide):
    text = (CLIENT / guide / "README.md").read_text(encoding="utf-8")

    assert "[Setting names](../README.md#setting-names)" in text


def test_the_java_guide_tables_use_one_set_of_names():
    """Its TestNG table once gave only TESTLOOKUP_URL / TESTLOOKUP_PROJECT_ID
    while the configuration table gave TESTLOOKUP_ENDPOINT / TESTLOOKUP_PROJECT."""
    text = (CLIENT / "java" / "README.md").read_text(encoding="utf-8")
    testng = text.split("## TestNG", 1)[1].split("\n## ", 1)[0]
    chain = text.split("## Configuration chain", 1)[1].split("\n## ", 1)[0]

    for name in ("TESTLOOKUP_ENDPOINT", "TESTLOOKUP_PROJECT`", "testlookup.endpoint", "testlookup.api.key"):
        assert name in testng and name in chain, name
    listener = (CLIENT / "java/src/main/java/io/testlookup/testng/TestLookupListener.java").read_text(
        encoding="utf-8")
    parameters = set(re.findall(r'resolve\(suite,\s*"(testlookup\.[A-Za-z.]+)"', listener))
    first_column = set(re.findall(r"`(testlookup\.[A-Za-z.]+)`", "\n".join(
        line.split("|")[1] for line in testng.splitlines() if line.startswith("| `testlookup."))))
    assert first_column == parameters, "the first column is the suite parameters the listener reads"


def test_the_readme_quotes_the_lines_the_plugin_prints(wire, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", "http://testlookup.test")
    monkeypatch.setenv("TESTLOOKUP_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TESTLOOKUP_PROJECT", "EverGreen")
    monkeypatch.setenv("TESTLOOKUP_BUILD", "b-1")
    on = run_pytest_session(results=2)

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    wire.answer = refuse
    down = run_pytest_session(strict=True)

    def shape(line: str) -> str:
        for value, name in (("http://testlookup.test", "<server address>"), ("EverGreen", "<project>"),
                            ("b-1", "<build>"), ("r-1", "<run id>"), ("2 results", "<n> results")):
            line = line.replace(value, name)
        return line

    for line in on.lines + down.header:
        assert shape(line) in README, shape(line)
    assert down.summary[0].rsplit(". ", 1)[1] in README, "the strict sentence"
