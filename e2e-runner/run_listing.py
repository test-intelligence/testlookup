"""Read a reporter run's test listing once it shows every test the run counts.

A live run's counters are complete before all of its tests are stored. The
server adds a batch to the counters when it accepts it; the persist task then
stores the accepted batches one after another, and removes each from the live
buffer after its commit. A build whose listing read the stored rows before the
buffer could answer fewer tests than the run counts while a batch moved between
the two (shown on real stores in
``backend/tests/integration/test_run_tests_listing_during_drain_postgres_redis.py``).
Release journey TL-SDK-002 read the listing once, straight after the counters
were complete, and a hosted campaign ended NO_GO on that one answer.

A hosted campaign runs the product images of a commit on ``main`` with the
journeys of the branch under test, so a journey has to hold on a build with or
without the listing fix. It reads the listing until the total is the one the
counters gave, inside the deadline the journey already has, and makes its
assertions on that last answer.
"""

import time


def complete_listing(read, total, deadline, *, clock=time.monotonic, sleep=time.sleep, pause=0.5):
    """The listing ``read()`` answers, read again until its ``total`` is ``total``.

    ``read`` returns the listing's JSON. Once ``deadline`` (a ``clock`` value)
    has passed the last answer is returned as it is, complete or not: the
    journey asserts on it, so a listing that never completes fails there with
    the answer it gave. There is always at least one read.
    """
    while True:
        rows = read()
        if rows["total"] == total or clock() >= deadline:
            return rows
        sleep(pause)
