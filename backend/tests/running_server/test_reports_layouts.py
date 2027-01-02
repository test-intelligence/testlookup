"""The layouts in which real tools write each report format."""

from functools import partial

from reports_in_depth_support import (
    LAYOUTS,
    differences,
    filed,
    judge_formats,
    report,
    store_formats,
    together,
)
from reports_support import JSON, listed_tests

BLOB = "application/octet-stream"


def layout(form, what):
    return next(one for one in LAYOUTS[form][0]() if one.what == what)


def test_reports_layouts_of_every_format(lead, new_project):
    """Three archives hold every layout; three files are sent alone, under the names and content types that real clients send."""
    project, other = new_project(), new_project()
    mixed = [
        ("junit", "robot", "testng", "pytest", "nunit", "trx", "xunit", "cucumber"),
        ("playwright", "cypress"),
        ("allure",),
    ]
    alone = [
        ("junit as results", "auto", ("results", BLOB), layout("junit", "pytest")),
        ("trx as u_PC_2026.trx", "auto", ("u_PC_2026.trx", BLOB), layout("trx", "definitions before results")),
    ]
    labelled = layout("allure", "suite labels")
    sends = (
        [partial(store_formats, lead, project, forms) for forms in mixed]
        + [
            partial(
                filed,
                lead,
                project,
                "one result file",
                labelled.raw,
                "auto",
                JSON,
                "One Allure result outside an archive",
            )
        ]
        + [
            partial(filed, lead, other, what, one.raw, asked, kind, f"The file {what}")
            for what, asked, kind, one in alone
        ]
    )
    stored = together(lambda send: send(), sends)
    problems = [problem for formats in stored[:3] for problem in judge_formats(lead, project, *formats)]
    if [(row["test_name"], row["status"], row["suite_name"]) for row in listed_tests(lead, stored[3])[0]] != [
        ("al labelled", "PASSED", "Größe")
    ]:
        problems.append("one Allure result outside an archive")
    problems += [
        f"{what}: {problem}"
        for (what, _, _, one), run in zip(alone, stored[4:], strict=True)
        for problem in differences(lead, run, [one])
    ]
    report(problems, "Report layouts stored wrongly")
