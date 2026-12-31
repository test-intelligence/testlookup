"""A misspelt setting is named, and a setting of another tool is left alone.

``TESTLOOKUP_APIKEY`` is never read, so the run reports nothing and says
nothing (issues 985, 996). The pytest plugin now names such near-misses, and
keys in testlookup.properties / testlookup.yaml that nothing reads.

The server, its deploy scripts, the CLI and the MCP server use many other
``TESTLOOKUP_*`` variables. Those must never be called a misspelling, so only
a name close to a known one is reported.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import testlookup_reporter as tr
from sdk_wire import run_pytest_session

CLIENT = Path(__file__).resolve().parents[1]

#: Names the SDK sources mention that are not settings: prefixes used in prose
#: ("TESTLOOKUP_CI_*"), a variable a comment records as removed, and the
#: misspelling a comment gives as its example.
NOT_SETTINGS = {"TESTLOOKUP_", "TESTLOOKUP_CI_", "TESTLOOKUP_UPLOAD_MODE", "TESTLOOKUP_APIKEY"}

#: Every other TESTLOOKUP_* name in this repository on 2026-12-31 (CLI, MCP
#: server, deploy scripts, CI workflows, e2e runner). None is a reporter setting.
OTHER_TOOLS = """
PROFILE CONFIG_DIR API_URL WEB_URL USERNAME PASSWORD ACCESS_TOKEN ENV_FILE USER
REQUEST_TIMEOUT AUTH_TIMEOUT AUTH_MAX_CONNECTIONS MCP_TOKEN MCP_URL MCP_OAUTH
MCP_READ_ONLY MCP_API_KEY_AUTH MCP_ALLOWED_HOSTS MCP_RESOURCE_SECRET
TELEMETRY_INSTALLATION TELEMETRY_ENVIRONMENT OTLP_TRACES_ENDPOINT VERSION
REGISTRY IMAGE MONGO_IMAGE ORIGIN ORIGIN_INVALID FRONTEND K3S_ENV
POSTGRES_TEST_DSN SIGNAL_PROJECT_ID PROMETHEUS_URL LOKI_URL JAEGER_URL
DISPOSABLE_SIGNAL_GATE WORKER_PROCESS_GENERATION ROOT_USER_READY
S3_TEST_ENDPOINT S3_TEST_ACCESS_KEY S3_TEST_SECRET_KEY RUN_REDIS_INTEGRATION
RUN_COMPOSE_QUEUE_PROOF RUN_CELERY_VISIBILITY REQUIRE_H06_BOUNDARY
H06_EVIDENCE_PATH MONGO_EVENT_TEST_URI VALKEY_OPERATIONAL_TEST_URL
TEST_RUNSUITE_HELPER
""".split()


def test_the_known_names_are_every_variable_the_python_sdk_reads():
    """Built from ENV_MAP, plus the two the pytest plugin reads itself. A new
    os.environ read in client/*.py that is missing here fails this test."""
    in_source: set[str] = set()
    for module in sorted(CLIENT.glob("*.py")):
        in_source.update(re.findall(r"TESTLOOKUP_[A-Z0-9_]*", module.read_text(encoding="utf-8")))

    known = set(tr.known_env_names())
    other_tools = set(tr.OTHER_TOOL_ENV_NAMES) | set(tr.OTHER_TOOL_ENV_PREFIXES)

    assert set(tr.ConfigLoader.ENV_MAP) <= known
    assert not known & other_tools
    assert in_source - NOT_SETTINGS - other_tools == known
    assert {"TESTLOOKUP_URL", "TESTLOOKUP_API_KEY"} <= known, "the CLI reads these too"


@pytest.mark.parametrize(
    "name, meant",
    [
        ("TESTLOOKUP_APIKEY", "TESTLOOKUP_API_KEY"),
        ("TESTLOOKUP_API_KEYS", "TESTLOOKUP_API_KEY"),
        ("TESTLOOKUP_PROJET", "TESTLOOKUP_PROJECT"),
        ("TESTLOOKUP_PROJECTID", "TESTLOOKUP_PROJECT_ID"),
        ("TESTLOOKUP_ENDPIONT", "TESTLOOKUP_ENDPOINT"),
        ("TESTLOOKUP_TOKENS", "TESTLOOKUP_TOKEN"),
        ("TESTLOOKUP_BRANCHE", "TESTLOOKUP_BRANCH"),
        ("testlookup_api_key", "TESTLOOKUP_API_KEY"),
    ],
)
def test_a_misspelt_variable_is_matched_to_the_one_meant(name, meant):
    assert tr.unknown_env_settings({name: "x"}) == [(name, meant)]


def test_known_empty_and_unprintable_names_are_not_reported():
    env = {name: "x" for name in tr.known_env_names()}
    env["TESTLOOKUP_APIKEY"] = ""  # set to nothing: not a setting anyone made
    env["TESTLOOKUP_API KEY"] = "x"  # not a name a shell can set; never printed

    assert tr.unknown_env_settings(env) == []
    assert tr.unknown_env_settings({"TESTLOOKUP_APIKEY": "x"}) != [], "the check is live"


@pytest.mark.parametrize("suffix", OTHER_TOOLS)
def test_a_variable_of_another_testlookup_tool_is_never_a_misspelling(suffix):
    assert tr.unknown_env_settings({"TESTLOOKUP_" + suffix: "x"}) == []


def test_the_cli_and_mcp_variables_are_exempt_whatever_the_cutoff(monkeypatch):
    """TESTLOOKUP_URL and TESTLOOKUP_API_KEY are settings here too; the rest are
    exempt by name, not by how unlike a setting they happen to be."""
    monkeypatch.setattr(tr, "NEAR_MISS_CUTOFF", 0.0)  # everything is a near miss now
    env = {name: "x" for name in ("TESTLOOKUP_URL", "TESTLOOKUP_API_KEY", "TESTLOOKUP_PROFILE",
                                  "TESTLOOKUP_API_URL", "TESTLOOKUP_MCP_TOKEN",
                                  "TESTLOOKUP_OTLP_LOGS_ENDPOINT", "TESTLOOKUP_ZZZ")}

    assert [name for name, _ in tr.unknown_env_settings(env)] == ["TESTLOOKUP_ZZZ"]


# ── config files ──────────────────────────────────────────────────────────────

def test_unread_properties_keys_are_named_with_the_key_meant(wire):
    Path("testlookup.properties").write_text(
        "testlookup.endpoint=http://testlookup.test\n"
        "testlookup.apiKey=qai_not_a_real_key\n"
        "testlookup.projet=EverGreen\n"
        "testlookup.colour=blue\n"
        "testlookup.token qai_slipped_into_the_key = x\n"
        "rp.endpoint=http://elsewhere.test\n",
        encoding="utf-8",
    )

    assert tr.ConfigLoader.unknown_file_keys() == [
        ("testlookup.apiKey", "testlookup.api.key"),
        ("testlookup.projet", "testlookup.project"),
        ("testlookup.colour", None),
    ], "a key that is not a plain name is never returned, so never printed"
    assert tr.ConfigLoader.get(tr.ConfigLoader.load(), "server.url") == "http://testlookup.test"


def test_unread_yaml_keys_are_named_with_their_place(wire):
    pytest.importorskip("yaml")
    Path("testlookup.yaml").write_text(
        "server:\n  url: http://testlookup.test\n  uri: http://typo.test\n"
        "reporting:\n  batch_size: 10\n"
        "testlookup.endpoint: http://flat.test\n",
        encoding="utf-8",
    )

    assert tr.ConfigLoader.unknown_file_keys() == [
        ("server.uri", "server.url"),
        ("testlookup.endpoint", "server.url"),
    ]


def test_every_documented_yaml_key_is_known(wire):
    yaml = pytest.importorskip("yaml")
    example = (CLIENT / "testlookup.yaml.example").read_text(encoding="utf-8")
    # Commented-out keys are documented too: uncomment "  # key: value" lines.
    example = re.sub(r"^(\s+)# ([a-z_]+:.*)$", r"\1\2", example, flags=re.M)
    Path("testlookup.yaml").write_text(example, encoding="utf-8")

    assert set(yaml.safe_load(example)) == {"server", "auth", "project", "reporting", "ci"}
    assert tr.ConfigLoader.unknown_file_keys() == []


def test_a_file_that_cannot_be_read_gives_no_hint_and_no_error(wire):
    Path("testlookup.properties").write_bytes(b"\xff\xfe\x00not utf-8")

    assert tr.ConfigLoader.unknown_file_keys() == []
    assert tr.setting_hints() == []


# ── what the pytest plugin prints ─────────────────────────────────────────────

def test_the_plugin_names_each_unknown_setting_once(wire, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_APIKEY", "qai_not_a_real_key")
    Path("testlookup.properties").write_text("testlookup.projet=EverGreen\n", encoding="utf-8")

    run = run_pytest_session()

    assert run.header[1:] == [
        "testlookup: unknown setting TESTLOOKUP_APIKEY (did you mean TESTLOOKUP_API_KEY?)",
        "testlookup: unknown setting testlookup.projet (did you mean testlookup.project?)",
    ]
    assert run.summary == [], "said once, in the header"
    assert "qai_not_a_real_key" not in "\n".join(run.lines)


def test_many_unknown_settings_are_cut_short(wire):
    keys = "".join(f"testlookup.extra{i}=x\n" for i in range(9))
    Path("testlookup.properties").write_text(keys, encoding="utf-8")

    hints = tr.setting_hints()

    assert len(hints) == 6 and hints[-1] == "testlookup: ... and 4 more unknown settings"
