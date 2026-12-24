"""A test that replaces the logging setup does not leave its own to the tests after it (``_keep_the_logging_setup``).

Two files did (one reloads ``app.main``, one called ``reset_defaults``), and tests elsewhere that read captured log
lines failed when the whole suite ran in one process.
"""
from __future__ import annotations

import pytest
import structlog
from structlog.testing import capture_logs

pytestmark = pytest.mark.regression


@pytest.fixture(scope="module")
def log():
    """A logger under a setup like the application's: it keeps the processors it was first used with.

    Not a module-level name: pytest asks each of those for a fixture marker while it collects, and that is a first use.
    """
    before, was_set = structlog.get_config(), structlog.is_configured()
    structlog.configure(processors=[structlog.processors.KeyValueRenderer()], cache_logger_on_first_use=True)
    yield structlog.get_logger("tests.logging_setup")
    structlog.configure(**before) if was_set else structlog.reset_defaults()


@pytest.mark.parametrize("replace", [structlog.reset_defaults, lambda: structlog.configure(processors=[])],
                         ids=["reset", "configured-anew"])
def test_a_test_replaces_the_setup(log, replace):
    log.info("first use")
    replace()


def test_the_next_test_still_reads_captured_lines(log):
    with capture_logs() as lines:
        log.info("seen")
    assert [line["event"] for line in lines] == ["seen"]
