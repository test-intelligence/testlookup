"""The data an upgrade from 0.1.1 brings into the newer tables: its names (TM-9). Pure: no session, no I/O."""
from __future__ import annotations

from typing import Mapping

from app.services.test_plan_run_vocab import BACKFILL as PLAN_RUNS
from app.services.test_plan_run_vocab import PARITY as PLAN_RUNS_CHECK

PLAN_HISTORY = "test_plan_history"
STRATEGY_HISTORY = "test_strategy_history"
REQUIREMENTS = "requirements"

#: The four kinds, in the order they are shown. Each is also the name of its copies in ``data_backfills``.
NAMES: tuple[str, ...] = (PLAN_RUNS, PLAN_HISTORY, STRATEGY_HISTORY, REQUIREMENTS)
#: The name of each kind's nightly comparison in ``data_backfills``.
CHECKS: Mapping[str, str] = {
    PLAN_RUNS: PLAN_RUNS_CHECK,
    PLAN_HISTORY: "test_plan_history_parity",
    STRATEGY_HISTORY: "test_strategy_history_parity",
    REQUIREMENTS: "requirement_parity",
}
#: How many differences a comparison names.
SAMPLE = 50
#: A copy that has not moved for this long was stopped: its worker is gone (a task's limit is 15 minutes).
STOPPED_AFTER_MINUTES = 20
