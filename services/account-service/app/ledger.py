"""Atomic, idempotent money movements (context/03 section 3).

Idempotency key = (reference_id, account_id, direction) in balance_movements. A repeat returns
the stored result with replayed=true. A concurrent duplicate loses on the UNIQUE constraint,
its whole transaction (including the balance UPDATE) rolls back, and we re-read the winner.
"""
import uuid
from decimal import Decimal

import psycopg

from . import db
from .core import ApiError

_INSERT_MOVEMENT = ("INSERT INTO balance_movements (reference_id, account_id, direction, amount, balance_after) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING *")


def _not_found() -> ApiError:
    return ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")


def _insufficient(requested: Decimal, available: Decimal) -> ApiError:
    return ApiError(409, "INSUFFICIENT_FUNDS",
                    f"Insufficient funds: requested {requested:.2f}, available {available:.2f}")


def _movement(conn, ref: uuid.UUID, account_id: uuid.UUID, direction: str) -> dict | None:
    return conn.execute("SELECT * FROM balance_movements WHERE reference_id = %s AND account_id = %s "
                        "AND direction = %s", (ref, account_id, direction)).fetchone()


def _movement_out(m: dict, replayed: bool) -> dict:
    return {"account_id": m["account_id"], "reference_id": m["reference_id"], "direction": m["direction"],
            "amount": m["amount"], "balance_after": m["balance_after"], "ledger_seq": m["movement_seq"],
            "replayed": replayed}


def apply_movement(account_id: uuid.UUID, direction: str, amount: Decimal, ref: uuid.UUID) -> dict:
    """Single conditional UPDATE + ledger row in one transaction. direction is DEBIT or CREDIT."""
    try:
        with db.connect() as conn:
            existing = _movement(conn, ref, account_id, direction)
            if existing:
                return _movement_out(existing, True)
            if direction == "DEBIT":
                row = conn.execute("UPDATE accounts SET balance = balance - %s WHERE account_id = %s "
                                   "AND status = 'ACTIVE' AND balance >= %s RETURNING balance",
                                   (amount, account_id, amount)).fetchone()
                if row is None:
                    # A concurrent duplicate may have committed while we waited on the row lock.
                    existing = _movement(conn, ref, account_id, direction)
                    if existing:
                        return _movement_out(existing, True)
                    acct = conn.execute("SELECT balance FROM accounts WHERE account_id = %s",
                                        (account_id,)).fetchone()
                    raise _not_found() if acct is None else _insufficient(amount, acct["balance"])
            else:
                row = conn.execute("UPDATE accounts SET balance = balance + %s WHERE account_id = %s "
                                   "AND status = 'ACTIVE' RETURNING balance", (amount, account_id)).fetchone()
                if row is None:
                    raise _not_found()
            m = conn.execute(_INSERT_MOVEMENT, (ref, account_id, direction, amount, row["balance"])).fetchone()
            return _movement_out(m, False)
    except psycopg.errors.UniqueViolation:
        with db.connect() as conn:
            return _movement_out(_movement(conn, ref, account_id, direction), True)


def _transfer_out(ref: uuid.UUID, debit: dict, credit: dict, replayed: bool) -> dict:
    side = lambda m: {"account_id": m["account_id"], "balance_after": m["balance_after"],  # noqa: E731
                      "ledger_seq": m["movement_seq"]}
    return {"reference_id": ref, "from": side(debit), "to": side(credit), "replayed": replayed}


def _transfer_replay(conn, from_id: uuid.UUID, to_id: uuid.UUID, ref: uuid.UUID) -> dict | None:
    debit = _movement(conn, ref, from_id, "DEBIT")
    credit = _movement(conn, ref, to_id, "CREDIT")
    return _transfer_out(ref, debit, credit, True) if debit and credit else None


def transfer(from_id: uuid.UUID, to_id: uuid.UUID, amount: Decimal, ref: uuid.UUID) -> dict:
    """Lock both rows (ordered by account_id), check funds, debit + credit + 2 movements, one transaction."""
    if from_id == to_id:
        raise ApiError(400, "SAME_ACCOUNT_TRANSFER", "Source and destination accounts must be different")
    try:
        with db.connect() as conn:
            replay = _transfer_replay(conn, from_id, to_id, ref)
            if replay:
                return replay
            rows = conn.execute("SELECT account_id, balance FROM accounts WHERE account_id = ANY(%s) "
                                "AND status = 'ACTIVE' ORDER BY account_id FOR UPDATE",
                                ([from_id, to_id],)).fetchall()
            # Re-check after the locks: a concurrent duplicate may have committed while we waited.
            replay = _transfer_replay(conn, from_id, to_id, ref)
            if replay:
                return replay
            by_id = {r["account_id"]: r for r in rows}
            if from_id not in by_id or to_id not in by_id:
                raise _not_found()
            if by_id[from_id]["balance"] < amount:
                raise _insufficient(amount, by_id[from_id]["balance"])
            from_bal = conn.execute("UPDATE accounts SET balance = balance - %s WHERE account_id = %s "
                                    "RETURNING balance", (amount, from_id)).fetchone()["balance"]
            to_bal = conn.execute("UPDATE accounts SET balance = balance + %s WHERE account_id = %s "
                                  "RETURNING balance", (amount, to_id)).fetchone()["balance"]
            debit = conn.execute(_INSERT_MOVEMENT, (ref, from_id, "DEBIT", amount, from_bal)).fetchone()
            credit = conn.execute(_INSERT_MOVEMENT, (ref, to_id, "CREDIT", amount, to_bal)).fetchone()
            return _transfer_out(ref, debit, credit, False)
    except psycopg.errors.UniqueViolation:
        with db.connect() as conn:
            replay = _transfer_replay(conn, from_id, to_id, ref)
        if replay is None:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "reference_id was already used for a different operation")
        return replay
