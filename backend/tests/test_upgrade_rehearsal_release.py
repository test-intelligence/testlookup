"""Which copies the upgrade rehearsal takes back to the last release before it starts (TM-9 M6).

``scripts/rehearse_upgrade.py`` runs against PostgreSQL in ``tests/integration/test_upgrade_rehearsal_postgres.py``.
Here: the rule alone, read from the migrations this version has.
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

import pytest

from scripts import rehearse_upgrade as rehearsal

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = sorted(path.name[:4] for path in (BACKEND / "migrations" / "versions").glob("[0-9][0-9][0-9][0-9]_*.py"))


def test_the_release_is_the_revision_its_database_was_left_at():
    """The dump that release 0.1.1 wrote, which the rehearsal is tested on, is at that revision."""
    dump = gzip.decompress((BACKEND / "tests" / "fixtures" / "database_0_1_1.sql.gz").read_bytes()).decode("utf-8")
    at = re.search(r"INSERT INTO public\.alembic_version VALUES\s*\('(\w+)'\);", dump)
    assert at and at.group(1) == rehearsal.RELEASED == "0282"
    assert rehearsal.RELEASE == "0.1.1"


@pytest.mark.parametrize("start", ["0283", "0287", VERSIONS[-1]])
def test_a_copy_past_the_release_is_taken_back_to_it(start: str):
    assert start > rehearsal.RELEASED
    assert rehearsal.released_before(start) == "0282"


@pytest.mark.parametrize("start", ["0282", "0281", "0100"])
def test_a_copy_at_the_release_or_before_it_starts_where_it_is(start: str):
    assert rehearsal.released_before(start) is None


def test_a_copy_of_a_version_this_one_does_not_know_is_refused():
    with pytest.raises(rehearsal.Problem, match="The copy is at revision 9999, which this version does not have"):
        rehearsal.released_before("9999")
