"""Check the audit tables against their signed checkpoints.

    python scripts/verify_audit_seal.py            # verify; exit 1 on any problem
    python scripts/verify_audit_seal.py --heads    # print each table's newest checkpoint

Reads every sealed audit row again and reports each stretch whose rows no
longer match the checkpoint that covers it, and each break in the chain of
checkpoints. Read-only; it can run while the application is serving.

``--heads`` prints the newest checkpoint of each table. Keep those values
somewhere other than this database: a chain cut back to an older checkpoint
is still consistent, and only a head recorded elsewhere shows the cut.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

# Run by path, Python looks for ``app`` next to this file; it is one folder up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.postgres import get_session_factory
from app.services import audit_seal


async def _run(heads_only: bool) -> dict:
    async with get_session_factory()() as db:
        if heads_only:
            return {"heads": await audit_seal.heads(db)}
        return await audit_seal.verify(db)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--heads", action="store_true", help="print each table's newest checkpoint; verify nothing")
    args = parser.parse_args()
    report = asyncio.run(_run(args.heads))
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.heads:
        return 0
    return 0 if report["intact"] else 1


if __name__ == "__main__":
    sys.exit(main())
