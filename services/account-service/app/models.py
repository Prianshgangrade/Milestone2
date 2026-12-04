"""Request models and JSON rendering (money as a JSON number with exactly 2 decimals)."""
import json
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

Amount = Annotated[Decimal, Field(gt=0, le=Decimal("10000000.00"), decimal_places=2)]


class OpenAccountIn(BaseModel):
    account_type: Literal["SAVINGS", "CURRENT"]


class MovementIn(BaseModel):
    amount: Amount
    reference_id: uuid.UUID


class TransferIn(BaseModel):
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: Amount
    reference_id: uuid.UUID


# ----------------------------------------------------------------------------- rendering
_MONEY_RE = re.compile(r'"@@money:(-?\d+\.\d{2})@@"')


def _encode(o: Any) -> Any:
    if isinstance(o, Decimal):
        return f"@@money:{o:.2f}@@"  # unquoted to a plain number below
    if isinstance(o, uuid.UUID):
        return str(o)
    if isinstance(o, datetime):
        return o.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    raise TypeError(f"not JSON serializable: {type(o).__name__}")


class MoneyJSON(JSONResponse):
    """Renders Decimal as e.g. 0.00 / 250.00, UUIDs as strings, datetimes as ISO-8601 UTC 'Z'."""

    def render(self, content: Any) -> bytes:
        text = json.dumps(content, default=_encode, ensure_ascii=False, separators=(",", ":"))
        return _MONEY_RE.sub(r"\1", text).encode("utf-8")


def account_public(row: dict) -> dict:
    return {k: row[k] for k in ("account_id", "account_number", "account_type", "balance",
                                "currency", "status", "created_at")}


def account_internal(row: dict) -> dict:
    return {k: row[k] for k in ("account_id", "account_number", "owner_user_id", "account_type",
                                "balance", "currency", "status")}
