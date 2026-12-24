"""What a partial update may do to a row: change any field, empty only those that may be empty."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import inspect


def refuse_empty_values(model: type, updates: Mapping[str, Any]) -> None:
    """422 when ``updates`` sends null for a column of ``model`` that must have a value.

    An update schema marks every field Optional, so that it can be left out.
    That also let an explicit null through: it reached the database and came
    back as a 500 (a JSON column even stored it).
    """
    columns: Any = inspect(model).columns
    empty = [
        name for name, value in updates.items()
        if value is None and name in columns and not columns[name].nullable
    ]
    if empty:
        raise HTTPException(status_code=422, detail=f"{', '.join(empty)} cannot be empty")
