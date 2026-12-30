from base64 import b64encode
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID


def sql_json_default(value: Any) -> str:
    """Convert the values of a SQL row that JSON has no type for (``default`` of ``json.dumps``)."""
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, timedelta, UUID)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return b64encode(value).decode("ascii")
    raise TypeError(f"Cannot convert SQL value of type {type(value).__name__} to JSON")
