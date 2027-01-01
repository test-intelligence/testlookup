"""Show or change the database's protection of the audit records.

    python scripts/audit_protection.py status
    python scripts/audit_protection.py on
    python scripts/audit_protection.py off --reason "Repair of project X" --operator lena

With the protection on, the database refuses every change to an audit record, a
signature or a saved version of a test case, plan or strategy; only TestLookup's
own retention purge, full project reset and deletion of an unused test plan
remove any. The same switch is under Admin > Security & access > Audit dashboard. ``on`` and ``off`` are
recorded in the settings audit log. ``off`` needs a reason: turn the protection
on again when the repair is done.

``status`` exits with 0 when the protection is on, and with 1 when it is not.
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
from app.services import audit_protection


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("status", "on", "off"))
    parser.add_argument("--reason", default="", help="why; needed to turn the protection off")
    parser.add_argument("--operator", default="", help="who runs this; kept in the audit log")
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> dict[str, object]:
    async with get_session_factory()() as db:
        if args.command != "status":
            await audit_protection.set_enabled(
                db, args.command == "on", reason=args.reason, actor=None,
                actor_name=(args.operator.strip() or "audit-protection-script")[:200],
            )
            await db.commit()
        state = await audit_protection.read_state(db)
        return {
            "status": state.status,
            "unprotected": list(state.unprotected),
            "switched_off_in_database": state.lifted,
            "changed_at": state.changed_at.isoformat() if state.changed_at else None,
            "changed_by": state.changed_by,
            "reason": state.reason,
        }


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    try:
        report = asyncio.run(_run(args))
    except audit_protection.ProtectionRefused as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 0 if args.command != "status" or report["status"] == "on" else 1


if __name__ == "__main__":
    sys.exit(main())
