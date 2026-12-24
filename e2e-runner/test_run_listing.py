"""A reporter journey reads the run's listing until it shows every counted test.

Release journey TL-SDK-002 (mocha) failed one hosted campaign at its
``total == 2`` check: it read ``GET /runs/{id}/tests`` once, straight after the
run's counters showed 2 tests, while the persist task was still moving the
batches from the live buffer into stored rows. ``run_listing`` says why a
journey has to hold on a build with or without the product's listing fix.
"""

from pathlib import Path

import pytest

from run_listing import complete_listing

LIVE = Path(__file__).resolve().parent / "live"
#: The journeys that run a real reporter, wait for the run's counters, then read its listing.
REPORTER_JOURNEYS = ("test_project.py", "test_sdk_frameworks.py")


class Listing:
    """A listing read at most once a step: each entry is the ``total`` it answers at that step."""

    def __init__(self, totals, pause=0.5):
        self.totals, self.pause = list(totals), pause
        self.reads, self.slept, self.now = 0, [], 0.0

    def read(self):
        total = self.totals[min(self.reads, len(self.totals) - 1)]
        self.reads += 1
        return {"total": total, "items": [{"test_name": f"case-{n}"} for n in range(total)]}

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def complete(self, total, deadline):
        return complete_listing(self.read, total, deadline, clock=self.clock, sleep=self.sleep, pause=self.pause)


def test_a_complete_listing_is_read_once():
    # A build with the listing fix answers every test the first time.
    listing = Listing([2])
    assert listing.complete(2, deadline=45)["total"] == 2
    assert (listing.reads, listing.slept) == (1, [])


@pytest.mark.parametrize("first", [0, 1], ids=["no test listed", "one of two listed"])
def test_a_listing_that_is_short_while_the_batches_are_stored_is_read_again(first):
    # A build without the fix: the first answer was made between a batch's
    # commit and its removal from the buffer, the next one after it.
    listing = Listing([first, 2])
    rows = listing.complete(2, deadline=45)
    assert rows["total"] == 2 and len(rows["items"]) == 2
    assert (listing.reads, listing.slept) == (2, [0.5])


def test_a_listing_that_never_completes_is_returned_short_when_the_deadline_passes():
    # The journey's own ``total`` assertion then fails on the answer it was given.
    listing = Listing([1])
    rows = listing.complete(2, deadline=2)
    assert rows["total"] == 1
    assert listing.reads == 5 and listing.now == 2.0


def test_a_deadline_that_has_passed_still_allows_one_read():
    # The counters can take the whole deadline; the listing is still read.
    listing = Listing([1, 2])
    listing.now = 50.0
    assert listing.complete(2, deadline=45)["total"] == 1
    assert (listing.reads, listing.slept) == (1, [])


def test_a_listing_longer_than_the_counters_is_not_accepted_early():
    # Only the counted total ends the wait; a different total is the journey's to refuse.
    listing = Listing([3])
    assert listing.complete(2, deadline=1)["total"] == 3
    assert listing.reads == 3


def test_the_reporter_journeys_read_the_listing_through_the_shared_wait():
    """No reporter journey decides on one read of the listing."""
    for name in REPORTER_JOURNEYS:
        text = (LIVE / name).read_text(encoding="utf-8")
        assert '"total_tests"] ==' in text, f"{name} no longer waits for the run's counters"
        assert text.count("complete_listing(") == 1, f"{name} does not read the listing with complete_listing"
        assert text.count("/tests\")") == 1, f"{name} reads a listing outside the shared wait"
