"""One number for "seven years" (issue 966).

Audit records and the compliance packs built from them are both kept seven years by default, and each had
its own number of days. Constants only: no ``app.*`` import.
"""
from __future__ import annotations

#: Any seven calendar years, two leap days included, so nothing leaves early.
SEVEN_YEARS_DAYS = 7 * 365 + 2
