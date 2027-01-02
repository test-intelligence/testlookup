"""Build JUnit reports, and the outcomes a correct server must store for them."""

import uuid
import xml.etree.ElementTree as ET

STORED = {"passed": "PASSED", "failure": "FAILED", "error": "BROKEN", "skipped": "SKIPPED"}


def report(**amounts):
    """``report(passed=2, failure=1)`` gives (JUnit bytes, {name: stored outcome}).

    Names are new each time, so a server cannot answer from an earlier run.
    """
    mark = uuid.uuid4().hex[:8]
    expected = {}
    suite = ET.Element("testsuite", name="suite_" + mark, tests=str(sum(amounts.values())))
    for kind, amount in amounts.items():
        for number in range(amount):
            name = f"case_{mark}_{kind}_{number}"
            case = ET.SubElement(suite, "testcase", classname="checks_" + mark, name=name, time="0.1")
            if kind != "passed":
                ET.SubElement(case, kind, message="synthetic")
            expected[name] = STORED[kind]
    return ET.tostring(suite), expected
