"""No tool result or resource is larger than the limit, and a cut one says what is missing.

Was: nothing bounded a result. The open-defects resource of a demo project with
91 defects was about 91,000 characters, and a chart of a year by eight series is
about 200 KB, past the limits that assistant clients document for one result.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import config  # noqa: E402
import result_size  # noqa: E402
import server  # noqa: E402
import untrusted  # noqa: E402
from resources import registry  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
RUN = "22222222-2222-4222-8222-222222222222"
TEST = "33333333-3333-4333-8333-333333333333"
LIMIT = config.DEFAULT_MAX_RESULT_CHARS
CUT = "_Cut to fit: "


@pytest.fixture
def backend(monkeypatch):
    """The registered server over the real MCP HTTP client; ``answer(request)`` gives each REST body."""
    monkeypatch.setattr(client, "_request_access_token", lambda: "qa-caller")
    monkeypatch.setattr(client.settings, "mcp_max_result_chars", LIMIT)

    def use(answer, action):
        async def run():
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json=answer(request)))
            async with httpx.AsyncClient(transport=transport, base_url="http://backend") as http:
                monkeypatch.setattr(client, "_client", http)
                return await action()
        return asyncio.run(run())

    return use


@pytest.fixture
def call(backend):
    return lambda tool, arguments, body: backend(lambda _request: body, lambda: server.mcp.call_tool(tool, arguments))


@pytest.fixture
def read(backend):
    def of(uri, body):
        contents = backend(lambda _request: body, lambda: server.mcp.read_resource(uri))
        return list(contents)[0].content
    return of


def text_of(result) -> str:
    return result.content[0].text


def runs(count: int) -> dict:
    items = [
        {"id": f"{number:08d}-2222-4222-8222-222222222222", "build_number": str(number), "branch": f"feature/branch-{number}",
         "status": "FAILED", "pass_rate": 50.0, "total_tests": 10, "duration_ms": 1000, "trigger_source": "ci",
         "start_time": "2026-12-26T10:00:00Z"}
        for number in range(count)
    ]
    return {"items": items, "total": count, "page": 1, "pages": 1}


# ── The setting ──────────────────────────────────────────────────────────────


def test_the_default_is_what_claude_code_still_shows_in_the_conversation() -> None:
    assert config.Settings.model_fields["mcp_max_result_chars"].default == LIMIT == 50_000


@pytest.mark.parametrize("value", [0, 10_000, 150_000])
def test_the_limit_can_be_changed_or_switched_off(value) -> None:
    assert config.Settings(mcp_max_result_chars=value).mcp_max_result_chars == value


@pytest.mark.parametrize("value", [-1, 1, 9_999])
def test_a_limit_with_no_room_for_a_result_stops_the_server(value) -> None:
    with pytest.raises(ValueError, match="TESTLOOKUP_MCP_MAX_RESULT_CHARS must be 0"):
        config.Settings(mcp_max_result_chars=value)


def test_switched_off_nothing_is_cut(call, read, monkeypatch) -> None:
    monkeypatch.setattr(client.settings, "mcp_max_result_chars", 0)
    assert len(text_of(call("list_test_runs", {"project_id": PROJECT}, runs(1000)))) > LIMIT * 2
    body = {"items": [{"id": number, "title": "x" * 900} for number in range(200)], "total": 200}
    assert len(json.loads(read(f"testlookup://projects/{PROJECT}/defects/open", body))["data"]["items"]) == 200


# ── Markdown tools ───────────────────────────────────────────────────────────


def test_a_long_table_keeps_its_start_and_its_end_and_says_what_is_missing(call) -> None:
    result = call("list_test_runs", {"project_id": PROJECT}, runs(1000))
    text = text_of(result)
    assert LIMIT * 0.9 < len(text) <= LIMIT
    # The start: heading, total, table header and the newest rows. The end: the last rows, the hints, the notice.
    assert text.startswith("## Test Runs") and "(1000 total)" in text.splitlines()[0]
    assert "| Build | Branch |" in text and "00000000-2222" in text and "00000999-2222" in text
    assert text.endswith(untrusted.NOTICE)
    assert text.count(CUT) == 1 and "the limit is 50,000" in text
    assert result.structured_content == {"result": text}

    kept = [int(number) for number in re.findall(r"`(\d{8})-2222-4222-8222-222222222222`", text)]
    said = int(re.search(r"Left out here: ([\d,]+) lines", text)[1].replace(",", ""))
    assert len(kept) + said == 1000 and kept == sorted(set(kept))
    assert max(b - a for a, b in zip(kept, kept[1:])) == said + 1                         # one gap, all of it stated


def test_no_line_and_no_id_is_cut_in_half(call, monkeypatch) -> None:
    cut = text_of(call("list_test_runs", {"project_id": PROJECT}, runs(1000)))
    monkeypatch.setattr(client.settings, "mcp_max_result_chars", 0)
    whole = set(text_of(call("list_test_runs", {"project_id": PROJECT}, runs(1000))).splitlines())
    assert [line for line in cut.splitlines() if line not in whole and not line.startswith(CUT)] == []


def test_a_result_at_the_limit_is_left_exactly_as_it_is() -> None:
    text = "a" * LIMIT
    assert result_size.cut_text(text, LIMIT, "") is text
    assert result_size.cut_text(text + "a", LIMIT, "") != text + "a"
    exact = {"ok": True, "text": "a" * (LIMIT - len('{"ok":true,"text":""}'))}
    assert len(result_size._compact(exact)) == LIMIT and result_size.cut_object(exact, LIMIT, "") is exact


def test_report_text_stays_marked_on_both_sides_of_a_cut() -> None:
    trace = "\n".join(f"at frame {number} of the module" for number in range(9000))
    text = untrusted.finalize("\n".join(["## Test", *untrusted.block(trace), "**review_state:** `pending_review`"]))
    cut = result_size.cut_text(text, LIMIT, "Ask for less.")
    assert len(cut) <= LIMIT
    before, after = cut.split(CUT)
    statement, rest = after.split("_\n\n", 1)
    assert before.count(untrusted.OPEN) == before.count(untrusted.CLOSE) == 1
    assert rest.startswith(f"{untrusted.OPEN}\nat frame ")
    # Every line of the report is inside a marked block, and the server's own words are outside.
    outside = re.sub(f"{untrusted.OPEN}.*?{untrusted.CLOSE}", "", cut, flags=re.DOTALL)
    assert "at frame" not in outside and "Ask for less." in outside and "review_state" in outside


def test_a_code_block_is_closed_and_opened_again_around_a_cut() -> None:
    rows = "\n".join(f'  "field {number}": {number},' for number in range(9000))
    text = untrusted.finalize("\n".join(["## Output", untrusted.OPEN, "```json", rows, "```", untrusted.CLOSE]))
    before, after = result_size.cut_text(text, LIMIT, "").split(CUT)
    assert before.rstrip().endswith(f"```\n{untrusted.CLOSE}")
    assert after.split("_\n\n", 1)[1].startswith(f"{untrusted.OPEN}\n```\n")


@pytest.mark.parametrize("filler", ["word ", "x"])
def test_one_very_long_line_is_cut_and_its_mark_is_closed(filler) -> None:
    text = untrusted.finalize("## T\n" + untrusted.inline(filler * (200_000 // len(filler))))
    cut = result_size.cut_text(text, LIMIT, "")
    assert LIMIT * 0.8 < len(cut) <= LIMIT and cut.count(untrusted.OPEN) == cut.count(untrusted.CLOSE)
    assert "Left out here: 1 line (" in cut


def test_a_cut_never_stops_inside_a_delimiter() -> None:
    marked = "<test-output>z</test-output>"
    text = marked * 4000
    ends = {result_size._head_end(text, most) for most in range(20_000, 20_000 + len(marked))}
    for end in ends:
        rest = text[:end].replace(untrusted.OPEN, "").replace(untrusted.CLOSE, "")
        assert "<" not in rest, text[end - 20:end]


def test_the_review_state_of_a_report_survives_the_cut(call) -> None:
    body = {
        "run_id": RUN, "executive_summary": "\n".join(f"Finding {number} about the checkout flow." for number in range(4000)),
        "review": {"state": "pending_review", "message": "Not reviewed yet."}, "ai_disclaimer": "AI-generated.",
    }
    text = text_of(call("get_run_summary", {"run_id": RUN}, body))
    assert CUT in text and len(text) <= LIMIT
    assert "**review_state:** `pending_review`" in text and "> AI-generated." in text


def test_the_data_statement_comes_back_when_the_cut_removed_it() -> None:
    rows = [f"row {number}" for number in range(20_000)]
    text = "\n".join([*untrusted.with_notice([untrusted.inline("a name"), *rows[:10_000]]), *rows[10_000:]])
    assert untrusted.NOTICE in text and untrusted.finalize(text) == text
    cut = result_size.cut_text(text, LIMIT, "")
    assert cut.count(untrusted.NOTICE) == 1 and len(cut) <= LIMIT


# ── JSON tools ───────────────────────────────────────────────────────────────


def test_a_chart_is_never_returned_with_some_of_its_points(call) -> None:
    series = [{"name": f"suite {index}", "points": [{"key": f"day {day}", "y": day, "n": 5} for day in range(365)]} for index in range(8)]
    body = {"metric": "executions", "series": series, "meta": {"totals": {"executions": 14_600}}}
    result = call("get_chart_data", {"group_by": ["day", "suite"], "project_id": PROJECT}, body).content[0].text
    data = json.loads(result)
    assert len(result) <= LIMIT and list(data)[0] == result_size.CUT_KEY
    assert "series" not in data and data["metric"] == "executions" and data["meta"] == body["meta"]
    statement = data[result_size.CUT_KEY]
    assert "`series`" in statement and "8 items, of which about " in statement
    assert "`top_n`" in statement and "`days`" in statement and data[untrusted.NOTICE_KEY] == untrusted.DATA_NOTICE


def test_an_object_keeps_every_field_that_fits_and_shortens_text() -> None:
    summary = "one line of the summary\n" * 4000 + "**review_state:** `pending_review`"
    data = {"ok": True, "next_cursor": "c-2", "summary": summary, "metrics": {"tests": ["x" * 20] * 9000}, "small": [1, 2]}
    cut = result_size.cut_object(data, LIMIT, "Ask for less.")
    assert len(result_size._compact(cut)) <= LIMIT
    assert cut["ok"] is True and cut["next_cursor"] == "c-2" and cut["small"] == [1, 2] and "metrics" not in cut
    assert cut["summary"].startswith("one line") and "**review_state:** `pending_review`" in cut["summary"]
    assert "`metrics`" in cut[result_size.CUT_KEY] and "`summary` (shortened" in cut[result_size.CUT_KEY]
    assert "`small`" not in cut[result_size.CUT_KEY]


def test_the_number_of_rows_it_suggests_really_fits() -> None:
    items = [{"id": number, "name": "n" * 700} for number in range(200)]
    statement = result_size.cut_object({"ok": True, "items": items}, LIMIT, "")[result_size.CUT_KEY]
    fits = int(re.search(r"about ([\d,]+) would fit", statement)[1])
    assert 40 <= fits < 200
    again = {"ok": True, "items": items[:fits]}
    assert result_size.cut_object(again, LIMIT, "") is again


def test_thousands_of_small_fields_are_counted_not_listed() -> None:
    data = {untrusted.NOTICE_KEY: untrusted.DATA_NOTICE, **{f"field_{number}": "v" * 20 for number in range(5000)}}
    cut = result_size.cut_object(data, LIMIT, "")
    said = int(re.search(r"and ([\d,]+) more fields", cut[result_size.CUT_KEY])[1].replace(",", ""))
    assert LIMIT * 0.8 < len(result_size._compact(cut)) <= LIMIT
    # The statement and the notice are the two keys that are not one of the 5,000 fields.
    assert len(cut) - 2 + result_size.FIELDS_NAMED + said == 5000 and cut[untrusted.NOTICE_KEY] == untrusted.DATA_NOTICE


@pytest.mark.parametrize("text", ['"quoted"\n' * 30_000, "日本語のテスト " * 20_000, "\\" * 90_000, "x" * 90_000])
def test_text_that_grows_in_json_still_fits(text) -> None:
    cut = result_size.cut_object({"ok": True, "log": text}, LIMIT, "")
    assert LIMIT * 0.5 < len(result_size._compact(cut)) <= LIMIT and cut["log"][:50] == text[:50]


def test_the_typed_release_answer_keeps_its_shape(call, backend) -> None:
    releases = [
        {"id": f"{number:08d}-5555-4555-8555-555555555555", "project_id": PROJECT, "name": f"Release {number}",
         "gate": {"verdict": "NO_GO", "blocking_reasons": ["reason " * 40] * 3, "blocking_total": 3, "decided_at": "2026-12-26T10:00:00Z"}}
        for number in range(120)
    ]
    result = backend(
        lambda request: {"items": releases} if request.url.path.endswith("/releases") else {"release_readiness": "RED", "avg_pass_rate_7d": 50, "total_executions_7d": 5},
        lambda: server.mcp.call_tool("check_release_readiness", {"project_id": PROJECT}),
    )
    text = text_of(result)
    assert len(text) <= LIMIT and CUT in text and text.startswith("## 🔴 Active release")
    assert result.structured_content["result"] == text
    assert len(result.structured_content["release_decisions"]) == 120


# ── What the statement tells the assistant to do ─────────────────────────────


def test_no_tool_that_writes_is_ever_suggested_again() -> None:
    def writes(project_id: str, limit: int = 5, page: int = 1):
        pass

    advice = result_size.how_to_ask_for_less(writes, read_only=False)
    assert "do not call it again" in advice and "`limit`" not in advice


def test_a_tool_whose_hints_are_unknown_counts_as_one_that_writes() -> None:
    def unknown(limit: int = 5):
        pass

    cut = result_size.limiter(unknown)("line\n" * 20_000)
    assert "do not call it again" in cut


def test_each_registered_tool_gets_advice_that_is_true_for_it() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == set(TOOL_HINTS)
    for name, tool in tools.items():
        function = server.mcp._tool_manager.get_tool(name).fn
        advice = result_size.how_to_ask_for_less(function, read_only=TOOL_HINTS[name].read_only)
        parameters = set(tool.input_schema.get("properties", {}))
        assert set(re.findall(r"`(\w+)`", advice)) <= parameters, name
        assert ("call this tool again" in advice) <= TOOL_HINTS[name].read_only, name
        assert ("next page" in advice) == (TOOL_HINTS[name].read_only and bool({"page", "cursor"} & parameters) and "again" in advice), name


def test_the_real_server_uses_each_tools_own_hints(call) -> None:
    text = text_of(call("list_test_runs", {"project_id": PROJECT}, runs(1000)))
    assert "call this tool again with a smaller `size`, fewer `days` or a `status`." in text
    assert "The next page does not hold what was left out here." in text


def test_what_the_server_adds_to_a_result_is_measured_too() -> None:
    class Server:
        def tool(self, *_args, **_kwargs):
            return lambda function: setattr(self, "function", function)

    async def list_things(limit: int = 5) -> str:
        return "a line\n" * ((LIMIT - 10) // 7)

    fake = Server()
    tools = untrusted.MarkedTools(fake)
    tools.limit_with(result_size.limiter)
    tools.tool()(list_things)
    text = asyncio.run(fake.function())
    assert len(asyncio.run(list_things())) < LIMIT and len(text) <= LIMIT and text.endswith(untrusted.BLANKET_NOTICE)


# ── Resources ────────────────────────────────────────────────────────────────


def test_open_defects_come_with_the_first_rows_and_the_true_total(read) -> None:
    items = [{"id": f"{number}", "title": f"Défaut {number}", "description": "d" * 900} for number in range(91)]
    text = read(f"testlookup://projects/{PROJECT}/defects/open", {"items": items, "total": 91})
    document = json.loads(text)
    shown = document["data"]["items"]
    assert len(text) <= LIMIT and list(document)[0] == result_size.CUT_KEY
    assert 40 < len(shown) < 91 and shown == items[:len(shown)] and document["data"]["total"] == 91
    assert f"the first {len(shown)} of 91 rows of `data.items` are shown" in document[result_size.CUT_KEY]
    assert "`get_defects`" in document[result_size.CUT_KEY]
    assert document["untrusted_content_notice"] == untrusted.DATA_NOTICE


def test_a_list_of_tiny_rows_still_names_how_many_there_were(read) -> None:
    """One pass of dropping rows does not leave room for the statement; the second must not restart the count."""
    document = json.loads(read(f"testlookup://runs/{RUN}", {"numbers": list(range(30_000))}))
    shown = len(document["data"]["numbers"])
    assert shown > 5000 and f"the first {shown:,} of 30,000 rows of `data.numbers`" in document[result_size.CUT_KEY]


def test_a_resource_first_gives_up_its_indentation_which_loses_nothing(read) -> None:
    body = {"items": [{"id": number, "status": "OPEN"} for number in range(1000)], "total": 1000}
    assert len(json.dumps(untrusted.envelope(body), indent=2)) > LIMIT
    text = read(f"testlookup://projects/{PROJECT}/defects/open", body)
    assert len(text) <= LIMIT and json.loads(text) == untrusted.envelope(body)


def test_a_resource_with_one_huge_text_shortens_the_text_and_keeps_the_record(read) -> None:
    body = {"id": TEST, "test_name": "pays by card", "error_message": "boom", "stack_trace": "at line\n" * 40_000}
    document = json.loads(read(f"testlookup://tests/{RUN}/{TEST}", body))
    trace = document["data"]["stack_trace"]
    assert document["data"]["test_name"] == "pays by card" and trace.startswith("at line\n")
    assert trace.endswith("310,000 more characters]") and "longer than 10,000 characters" in document[result_size.CUT_KEY]


@pytest.mark.parametrize("body", [
    {"steps": [{"log": "l" * 3000, "children": [{"log": "c" * 3000}] * 5}] * 100, "error": "e" * 90_000},
    {str(number): "v" * 30 for number in range(5000)},
    [{"id": number, "rows": list(range(2000))} for number in range(50)],
    {"one": [{"two": [["日本語" * 400] * 90]}]},
    {"texts": {str(number): "t" * 1900 for number in range(90)}},
])
def test_every_shape_fits_and_is_still_json(read, body) -> None:
    text = read(f"testlookup://runs/{RUN}", body)
    document = json.loads(text)
    assert len(text) <= LIMIT and list(document)[0] == result_size.CUT_KEY
    assert document["untrusted_content_notice"] == untrusted.DATA_NOTICE


def test_every_resource_goes_through_the_limit_and_names_where_the_rest_is() -> None:
    tree = ast.parse(inspect.getsource(registry.register))
    readers = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)]
    assert {reader.name for reader in readers} == set(registry.MORE) and len(readers) >= 11
    for reader in readers:
        returns = [node.value for node in ast.walk(reader) if isinstance(node, ast.Return)]
        assert returns, reader.name
        for value in returns:
            assert isinstance(value, ast.Call) and ast.unparse(value.func) == "json_document", reader.name
            assert ast.unparse(value.args[1]) == f"MORE['{reader.name}']", reader.name


def test_each_tool_a_resource_points_to_exists_and_only_reads() -> None:
    for name, more in registry.MORE.items():
        named = [word for word in re.findall(r"`(\w+)` tool", more)]
        assert named or "ci-verdict" in more, name
        assert all(TOOL_HINTS[tool].read_only for tool in named), name


# ── Every tool ───────────────────────────────────────────────────────────────


def test_every_tool_is_registered_with_the_limit_and_returns_something_it_can_cut() -> None:
    assert server.marked_tools._limit is result_size.limiter
    # These two have a fixed shape, so nothing can be cut out of them from outside: they keep within the
    # limit themselves, which ``test_mcp_search_fetch.py`` checks.
    shaped = {"search": "SearchResults", "fetch": "FetchedRecord"}
    for name in server.marked_tools.registered:
        function = inspect.unwrap(server.mcp._tool_manager.get_tool(name).fn)
        returned = str(inspect.signature(function).return_annotation)
        if name in shaped:
            assert returned == shaped[name]
            continue
        assert returned in {"str", "dict", "str | dict", "Annotated[CallToolResult, ReleaseReadiness]"}, (name, returned)


def test_the_instructions_tell_the_assistant_what_a_cut_result_means() -> None:
    assert "Cut to fit" in server.mcp.instructions and f"`{result_size.CUT_KEY}`" in server.mcp.instructions
    assert "Never present a cut result as complete" in server.mcp.instructions
