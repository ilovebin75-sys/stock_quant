"""V258: offline QQQM position recovery from durable checkpoints."""

import json
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

from order_journal_v144 import initialize, reserve
from durable_checkpoint_v161 import apply_snapshots, read_checkpoint
from journal_checkpoint_bridge_v256 import (
    update_intent_from_checkpoint,
    read_intent,
    snapshot,
    ORDER_NO,
    DAY,
)

INITIAL_SHARES = 1
INITIAL_COST = Decimal("276.73")


def initialize_position_db(path):
    with sqlite3.connect(path) as con:
        con.execute("""
            CREATE TABLE initial_position (
                symbol TEXT PRIMARY KEY,
                shares INTEGER NOT NULL,
                total_cost_usd TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE applied_orders (
                order_no TEXT PRIMARY KEY,
                side TEXT NOT NULL,
                filled_qty INTEGER NOT NULL,
                notional_usd TEXT NOT NULL
            )
        """)
        con.execute(
            "INSERT INTO initial_position VALUES (?, ?, ?)",
            ("QQQM", INITIAL_SHARES, str(INITIAL_COST)),
        )


def sync_position(path, checkpoint):
    """Idempotently store cumulative fill state, not incremental deltas."""
    order_no = checkpoint["order_no"]
    side = checkpoint["side"]
    qty = int(checkpoint["filled_qty"])
    notional = Decimal(str(checkpoint["notional_usd"]))

    if order_no == "000042873":
        raise ValueError("HISTORICAL_INITIAL_ORDER_REUSE_BLOCKED")

    if side != "BUY":
        raise ValueError("V258_BUY_ONLY_TEST")

    if qty < 0 or notional < 0:
        raise ValueError("INVALID_CHECKPOINT")

    with sqlite3.connect(path, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        prior = con.execute(
            "SELECT side, filled_qty, notional_usd "
            "FROM applied_orders WHERE order_no=?",
            (order_no,),
        ).fetchone()

        if prior:
            if prior[0] != side:
                raise ValueError("SIDE_CHANGED")

            if qty < prior[1]:
                raise ValueError("FILL_REGRESSION")

            if notional < Decimal(prior[2]):
                raise ValueError("NOTIONAL_REGRESSION")

        con.execute("""
            INSERT INTO applied_orders
                (order_no, side, filled_qty, notional_usd)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(order_no) DO UPDATE SET
                filled_qty=excluded.filled_qty,
                notional_usd=excluded.notional_usd
        """, (order_no, side, qty, str(notional)))


def calculate_position(path):
    with sqlite3.connect(path) as con:
        base = con.execute(
            "SELECT shares, total_cost_usd "
            "FROM initial_position WHERE symbol='QQQM'"
        ).fetchone()

        rows = con.execute(
            "SELECT filled_qty, notional_usd "
            "FROM applied_orders"
        ).fetchall()

    shares = base[0] + sum(row[0] for row in rows)
    total_cost = Decimal(base[1]) + sum(
        (Decimal(row[1]) for row in rows),
        Decimal("0"),
    )

    average = total_cost / shares if shares else Decimal("0")

    return {
        "shares": shares,
        "total_cost_usd": str(total_cost),
        "average_cost_usd": str(
            average.quantize(Decimal("0.0001"))
        ),
    }


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v258_") as td:
        root = Path(td)
        journal_db = root / "journal.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"
        position_db = root / "position.sqlite3"

        initialize(journal_db)
        initialize_position_db(position_db)

        key = reserve(
            journal_db,
            trading_day=DAY,
            slot="A",
            side="BUY",
            qty=2,
        )

        # Synthetic ACK, exclusively inside temporary DB.
        with sqlite3.connect(journal_db) as con:
            con.execute(
                "UPDATE intents SET broker_order_no=?, state='ACKED' "
                "WHERE intent_key=?",
                (ORDER_NO, key),
            )

        initial = calculate_position(position_db)
        assert initial["shares"] == 1
        assert initial["average_cost_usd"] == "276.7300"

        # First fill: 1 share at $280.
        apply_snapshots(
            checkpoint_db,
            [snapshot(1, "280.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=-1,
        )

        cp1 = read_checkpoint(checkpoint_db, ORDER_NO)
        update_intent_from_checkpoint(journal_db, key, cp1)
        sync_position(position_db, cp1)

        partial = calculate_position(position_db)
        assert partial["shares"] == 2
        assert partial["average_cost_usd"] == "278.3650"

        # Simulated restart and repeated recovery.
        update_intent_from_checkpoint(journal_db, key, cp1)
        sync_position(position_db, cp1)

        duplicate = calculate_position(position_db)
        assert duplicate == partial

        # Second fill: cumulative 2 shares, average $281.
        apply_snapshots(
            checkpoint_db,
            [snapshot(2, "281.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=0,
        )

        cp2 = read_checkpoint(checkpoint_db, ORDER_NO)

        # Simulated crash: checkpoint committed, journal and
        # position DB still reflect only the first fill.
        before_recovery = calculate_position(position_db)
        assert before_recovery["shares"] == 2

        # Restart recovery from the durable checkpoint.
        update_intent_from_checkpoint(journal_db, key, cp2)
        sync_position(position_db, cp2)

        completed = calculate_position(position_db)
        assert completed["shares"] == 3
        assert completed["total_cost_usd"] == "838.73"
        assert completed["average_cost_usd"] == "279.5767"

        # Repeat recovery; position must not change.
        update_intent_from_checkpoint(journal_db, key, cp2)
        sync_position(position_db, cp2)

        repeated = calculate_position(position_db)
        assert repeated == completed

        final_intent = read_intent(journal_db, key)
        assert final_intent["state"] == "FILLED"
        assert final_intent["filled_qty"] == 2

        return {
            "status": "V258_OFFLINE_POSITION_RECOVERY_PASS",
            "initial_position": initial,
            "after_first_fill": partial,
            "after_duplicate_recovery": duplicate,
            "before_second_recovery": before_recovery,
            "after_completed_fill": completed,
            "after_repeated_recovery": repeated,
            "final_journal_state": final_intent["state"],
            "historical_initial_share_included": True,
            "synthetic_ack_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V258_PASS")
