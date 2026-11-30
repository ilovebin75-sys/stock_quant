"""V259: offline QQQM sell, cost basis and duplicate recovery."""

import json
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

from durable_checkpoint_v161 import apply_snapshots, read_checkpoint
from position_recovery_v258 import (
    initialize_position_db,
    sync_position,
    calculate_position,
)

BUY_NO = "000099991"
SELL_NO = "000099992"


def row(order_no, side, qty, avg):
    return {
        "ord_no": order_no,
        "stk_cd": "QQQM",
        "slby_tp_nm": "매수" if side == "BUY" else "매도",
        "cntr_qty": str(qty),
        "cntr_uv": str(avg),
    }


def initialize_sell_ledger(path):
    with sqlite3.connect(path) as con:
        con.execute("""
            CREATE TABLE sell_ledger (
                order_no TEXT PRIMARY KEY,
                filled_qty INTEGER NOT NULL,
                proceeds_usd TEXT NOT NULL
            )
        """)


def sync_sell(path, checkpoint):
    if checkpoint["side"] != "SELL":
        raise ValueError("NOT_SELL")

    qty = int(checkpoint["filled_qty"])
    proceeds = Decimal(checkpoint["notional_usd"])

    if qty < 0 or proceeds < 0:
        raise ValueError("INVALID_SELL_CHECKPOINT")

    with sqlite3.connect(path, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        prior = con.execute(
            "SELECT filled_qty, proceeds_usd FROM sell_ledger "
            "WHERE order_no=?",
            (checkpoint["order_no"],),
        ).fetchone()

        if prior:
            if qty < prior[0] or proceeds < Decimal(prior[1]):
                raise ValueError("SELL_REGRESSION")

        con.execute("""
            INSERT INTO sell_ledger VALUES (?, ?, ?)
            ON CONFLICT(order_no) DO UPDATE SET
                filled_qty=excluded.filled_qty,
                proceeds_usd=excluded.proceeds_usd
        """, (checkpoint["order_no"], qty, str(proceeds)))


def position_with_sells(position_db, sell_db):
    buy_position = calculate_position(position_db)

    with sqlite3.connect(sell_db) as con:
        sales = con.execute(
            "SELECT filled_qty, proceeds_usd FROM sell_ledger"
        ).fetchall()

    starting_shares = buy_position["shares"]
    starting_cost = Decimal(buy_position["total_cost_usd"])
    average = starting_cost / starting_shares

    sold = sum(r[0] for r in sales)
    proceeds = sum(
        (Decimal(r[1]) for r in sales),
        Decimal("0"),
    )

    if sold > starting_shares:
        raise ValueError("SELL_EXCEEDS_HOLDINGS")

    remaining = starting_shares - sold
    cost_removed = average * sold
    realized = proceeds - cost_removed
    remaining_cost = starting_cost - cost_removed

    return {
        "shares": remaining,
        "average_cost_usd": str(
            average.quantize(Decimal("0.0001"))
            if remaining else Decimal("0")
        ),
        "remaining_cost_usd": str(
            remaining_cost.quantize(Decimal("0.0001"))
        ),
        "realized_pnl_usd": str(
            realized.quantize(Decimal("0.0001"))
        ),
        "sold_shares": sold,
    }


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v259_") as td:
        root = Path(td)
        position_db = root / "position.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"
        sell_db = root / "sell.sqlite3"

        initialize_position_db(position_db)
        initialize_sell_ledger(sell_db)

        # Reproduce V258 final position:
        # initial 1 share at $276.73 + 2 shares for $562.
        apply_snapshots(
            checkpoint_db,
            [row(BUY_NO, "BUY", 2, "281.00")],
            order_no=BUY_NO,
            order_qty=2,
            side="BUY",
            expected_version=-1,
        )
        sync_position(
            position_db,
            read_checkpoint(checkpoint_db, BUY_NO),
        )

        before = calculate_position(position_db)
        assert before["shares"] == 3
        assert before["total_cost_usd"] == "838.73"

        # Sell 1 share at $350, using existing V161 checkpoint.
        apply_snapshots(
            checkpoint_db,
            [row(SELL_NO, "SELL", 1, "350.00")],
            order_no=SELL_NO,
            order_qty=1,
            side="SELL",
            expected_version=-1,
        )

        sell_cp = read_checkpoint(checkpoint_db, SELL_NO)
        sync_sell(sell_db, sell_cp)

        after = position_with_sells(position_db, sell_db)

        assert after["shares"] == 2
        assert after["average_cost_usd"] == "279.5767"
        assert after["realized_pnl_usd"] == "70.4233"

        # Replaying the same sell must not subtract again.
        sync_sell(sell_db, sell_cp)
        duplicate = position_with_sells(position_db, sell_db)
        assert duplicate == after

        # An additional 3-share sell would exceed holdings.
        excess_sell_blocked = False
        try:
            apply_snapshots(
                checkpoint_db,
                [row("000099993", "SELL", 3, "350.00")],
                order_no="000099993",
                order_qty=3,
                side="SELL",
                expected_version=-1,
            )
            sync_sell(
                sell_db,
                read_checkpoint(
                    checkpoint_db, "000099993"
                ),
            )
            position_with_sells(position_db, sell_db)
        except ValueError as exc:
            excess_sell_blocked = (
                str(exc) == "SELL_EXCEEDS_HOLDINGS"
            )

        assert excess_sell_blocked

        return {
            "status": "V259_OFFLINE_SELL_RECOVERY_PASS",
            "before_sell": before,
            "after_sell": after,
            "duplicate_sell_recovery": duplicate,
            "excess_sell_detected": excess_sell_blocked,
            "synthetic_fills_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V259_PASS")
