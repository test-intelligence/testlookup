"""Re-scrub test names stored before names were scrubbed at ingest.

    python scripts/scrub_stored_names.py --dry-run     # count what would change
    python scripts/scrub_stored_names.py               # rewrite, page by page

Removes credential shapes (provider tokens, ``user:password@`` in a URL,
signed tokens) from the name fields of ``test_cases`` and
``canonical_test_cases``. Fingerprints are not changed, so history is
unaffected. Bounded, idempotent, and safe to run again after an interruption.
It can run while the application is serving; each page is its own short
transaction.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Run by path, Python looks for ``app`` next to this file; it is one folder up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.postgres import get_session_factory
from app.services.stored_name_scrub import scrub_canonical_names_batch, scrub_test_case_names_batch


async def _run(batch_size: int, dry_run: bool) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = {}
    session_factory = get_session_factory()
    for label, batch in (
        ("test_cases", scrub_test_case_names_batch),
        ("canonical_test_cases", scrub_canonical_names_batch),
    ):
        read = changed = 0
        after_id = None
        async with session_factory() as db:
            while True:
                count, after_id, altered = await batch(db, after_id=after_id, batch_size=batch_size)
                if not count:
                    break
                if dry_run:
                    await db.rollback()
                else:
                    await db.commit()
                read += count
                changed += altered
        totals[label] = {"read": read, "changed": changed}
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true", help="count the rows that would change; write nothing")
    args = parser.parse_args()
    totals = asyncio.run(_run(max(1, args.batch_size), args.dry_run))
    verb = "would change" if args.dry_run else "changed"
    for label, counts in totals.items():
        sys.stdout.write(f"{label}: read {counts['read']}, {verb} {counts['changed']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
