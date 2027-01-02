"""Small reports shared by parser and upload persistence tests."""
from __future__ import annotations

import base64
import io
import json
import zipfile

NESTED_JUNIT = """<testsuites>
  <testcase classname="C" name="beside"/>
  <testsuite name="outer">
    <testcase classname="C" name="direct" time="0"/>
    <testsuite name="inner"><testsuite name="leaf" time="0.1">
      <testcase classname="C" name="nested" time="0.1"><failure message="missing"/></testcase>
    </testsuite></testsuite>
  </testsuite>
</testsuites>"""


def theory_report(fmt: str) -> str:
    if fmt == "xunit":
        rows = "".join(
            f'<test name="N.T.Adds(x: {i})" type="N.T" method="Adds" result="{result}"/>'
            for i, result in enumerate(["Pass", "Pass", "Fail", "Pass"])
        )
        return f'<assemblies><assembly name="a.dll"><collection name="c">{rows}</collection></assembly></assemblies>'
    assert fmt == "trx"
    rows = "".join(
        f'<UnitTestResult testId="a" testName="Adds (x: {i})" outcome="{result}"/>'
        for i, result in enumerate(["Passed", "Passed", "Failed", "Passed"])
    )
    return (f"<TestRun><Results>{rows}</Results><TestDefinitions>"
            '<UnitTest id="a"><TestMethod className="N.T" name="Adds"/></UnitTest>'
            "</TestDefinitions></TestRun>")


SAME_NAME_FORMATS = ("junit", "playwright", "cypress", "robot", "cucumber", "allure", "archive")


def same_name_report(fmt: str) -> str:
    """One pass, one failure, different locations in a single report. Archive is Allure ZIP."""
    rows = (("One", "passed"), ("Two", "failed"))
    if fmt == "junit":
        return """<testsuites>
          <testsuite name="One"><testcase classname="C" name="same"/></testsuite>
          <testsuite name="Two"><testcase classname="C" name="same"><failure/></testcase></testsuite>
        </testsuites>"""
    if fmt == "playwright":
        return json.dumps({"suites": [
            {"title": scope, "file": "a.spec.ts", "specs": [
                {"title": "same", "tests": [{"results": [{"status": status}]}]},
            ]} for scope, status in rows
        ]})
    if fmt == "cypress":
        return json.dumps({"results": [{"file": "a.cy.ts", "suites": [
            {"title": scope, "tests": [{"title": "same", "state": status}]} for scope, status in rows
        ]}]})
    if fmt == "robot":
        return """<robot><suite name="Root">
          <suite name="One"><test name="same"><status status="PASS"/></test></suite>
          <suite name="Two"><test name="same"><status status="FAIL"/></test></suite>
        </suite></robot>"""
    if fmt == "cucumber":
        return json.dumps([{"name": "Feature", "uri": "a.feature", "elements": [
            {"id": f"feature;same;{scope}", "name": "same", "steps": [{"result": {"status": status}}]}
            for scope, status in rows
        ]}])
    assert fmt in ("allure", "archive")
    docs = [
        {"name": "same", "status": status, "uuid": f"attempt-{scope}", "historyId": scope,
         "parameters": [{"name": "x", "value": i}]}
        for i, (scope, status) in enumerate(rows)
    ]
    if fmt == "allure":
        return json.dumps(docs)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for doc in docs:
            archive.writestr(f"{doc['uuid']}-result.json", json.dumps(doc))
    return base64.b64encode(stream.getvalue()).decode("ascii")
