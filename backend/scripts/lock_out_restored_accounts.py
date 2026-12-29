"""Lock out accounts that a restore brought back although they had been erased.

    python scripts/lock_out_restored_accounts.py

With ``ERASURE_LEDGER_DIR`` set, each completed erasure leaves a small file
outside the database. After a restore from before an erasure the account is
back; this locks out every such account now (the hourly maintenance task does
the same later) and lists them. ``scripts/ops/restore.sh`` runs it before it
starts the application.

Exit status 3 while an erasure has to be run again, 0 otherwise; anything else
means that the check itself failed. The data of a locked-out account is still
there: an administrator runs the erasure again.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Run by path, Python looks for ``app`` next to this file; it is one folder up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.postgres import get_session_factory
from app.services import erasure_ledger


#: Not 1: that is what Python answers when the script itself fails.
ERASE_AGAIN = 3


async def _run() -> int:
    if not erasure_ledger.entries():
        sys.stdout.write("No erasure ledger entries: nothing to check.\n")
        return 0
    async with get_session_factory()() as db:
        locked = await erasure_ledger.lock_out_pending(db)
        await db.commit()
        waiting = await erasure_ledger.pending(db)
    sys.stdout.write(f"{len(locked)} restored account(s) locked out.\n")
    for entry in waiting:
        sys.stdout.write(f"  user {entry['user_id']}  erased {entry.get('erased_at')}  job {entry['job_id']}\n")
    return ERASE_AGAIN if waiting else 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
