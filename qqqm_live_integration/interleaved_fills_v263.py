"""V263: offline interleaved execution-event ledger."""

import json
import sqlite3
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

D = Decimal


def fmt(value):
    return str(
        value.quantize(
            D("0.0001"),
            rounding=ROUND_HALF_UP,
        )
    )


def initialize(path):
    with sqlite3.connect(path) as con:
        con.execute("""
            CREATE TABLE executions (
                execution_id TEXT PRIMARY KEY,
                sequence_no INTEGER NOT NULL UNIQUE,
                order_no TEXT NOT NULL,
                side TEXT NOT NULL,
                qty INTEGER NOT NULL CHECK(qty > 0),
                price_usd TEXT NOT NULL
            )
        """)


def record_execution(path, event):
    if event["side"] not in ("BUY", "SELL"):
        raise ValueError("INVALID_SIDE")

    qty = event["qty"]
    price = D(str(event["price_usd"]))

    if type(qty) is not int or qty <= 0:
        raise ValueError("INVALID_QUANTITY")

    if not price.is_finite() or price <= 0:
        raise ValueError("INVALID_PRICE")

    with sqlite3.connect(path, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        existing = con.execute(
            "SELECT sequence_no, order_no, side, qty, price_usd "
            "FROM executions WHERE execution_id=?",
            (event["execution_id"],),
        ).fetchone()

        incoming = (
            event["sequence_no"],
            event["order_no"],
            event["side"],
            qty,
            str(price),
        )

        if existing:
            old = (
                existing[0],
                existing[1],
                existing[2],
                existing[3],
                str(D(existing[4])),
            )

            if old != incoming:
                raise ValueError("CONFLICTING_EXECUTION_ID")

            return "DUPLICATE_IGNORED"

        con.execute(
            "INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?)",
            (
                event["execution_id"],
                *incoming,
            ),
        )

    return "RECORDED"


def replay(path):
    shares = 1
    cost = D("276.73")
    realized = D("0")

    with sqlite3.connect(path) as con:
        rows = con.execute(
            "SELECT execution_id, sequence_no, order_no, "
            "side, qty, price_usd "
            "FROM executions ORDER BY sequence_no"
        ).fetchall()

    history = []

    for execution_id, seq, order_no, side, qty, price in rows:
        amount = D(price) * qty

        if side == "BUY":
            shares += qty
            cost += amount
        else:
            if qty > shares:
                raise ValueError("SELL_EXCEEDS_HOLDINGS")

            average = cost / shares
            removed = average * qty
            realized += amount - removed
            shares -= qty
            cost -= removed

            if shares == 0:
                cost = D("0")

        history.append({
            "sequence": seq,
            "execution_id": execution_id,
            "order_no": order_no,
            "side": side,
            "shares": shares,
            "average_cost_usd": (
                fmt(cost / shares) if shares else "0.0000"
            ),
            "realized_pnl_usd": fmt(realized),
        })

    return {
        "shares": shares,
        "total_cost_usd": fmt(cost),
        "average_cost_usd": (
            fmt(cost / shares) if shares else "0.0000"
        ),
        "realized_pnl_usd": fmt(realized),
        "history": history,
    }


def audit():
    events = [
        {
            "execution_id": "SIM-E001",
            "sequence_no": 1,
            "order_no": "SIM-BUY-A",
            "side": "BUY",
            "qty": 1,
            "price_usd": "280",
        },
        {
            "execution_id": "SIM-E002",
            "sequence_no": 2,
            "order_no": "SIM-BUY-B",
            "side": "BUY",
            "qty": 1,
            "price_usd": "290",
        },
        {
            "execution_id": "SIM-E003",
            "sequence_no": 3,
            "order_no": "SIM-BUY-A",
            "side": "BUY",
            "qty": 1,
            "price_usd": "282",
        },
        {
            "execution_id": "SIM-E004",
            "sequence_no": 4,
            "order_no": "SIM-SELL-C",
            "side": "SELL",
            "qty": 1,
            "price_usd": "350",
        },
        {
            "execution_id": "SIM-E005",
            "sequence_no": 5,
            "order_no": "SIM-BUY-B",
            "side": "BUY",
            "qty": 1,
            "price_usd": "292",
        },
    ]

    with tempfile.TemporaryDirectory(
        prefix="qqqm_v263_"
    ) as directory:
        db = Path(directory) / "executions.sqlite3"
        initialize(db)

        for event in events:
            assert record_execution(db, event) == "RECORDED"

        first = replay(db)

        assert first["shares"] == 4
        assert first["average_cost_usd"] == "284.6369"
        assert first["realized_pnl_usd"] == "67.8175"

        # Reprocessing identical execution IDs must not duplicate.
        for event in events:
            assert (
                record_execution(db, event)
                == "DUPLICATE_IGNORED"
            )

        repeated = replay(db)
        assert repeated == first

        # Conflicting reuse of an execution ID must be blocked.
        conflict_blocked = False
        try:
            record_execution(
                db,
                dict(events[0], price_usd="999"),
            )
        except ValueError as exc:
            conflict_blocked = (
                str(exc) == "CONFLICTING_EXECUTION_ID"
            )

        assert conflict_blocked

        return {
            "status": "V263_INTERLEAVED_FILLS_PASS",
            "final_position": first,
            "duplicate_recovery_unchanged": repeated == first,
            "conflicting_execution_id_blocked": conflict_blocked,
            "execution_ids": "SYNTHETIC_ONLY",
            "actual_broker_execution_ids_verified": False,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(
        audit(),
        indent=2,
        ensure_ascii=False,
    ))
    print("V263_PASS")
