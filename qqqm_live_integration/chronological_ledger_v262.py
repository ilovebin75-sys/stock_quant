"""V262: offline chronological QQQM fill ledger."""

import json
import sqlite3
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from durable_checkpoint_v161 import apply_snapshots, read_checkpoint

D = Decimal


def money(value):
    return str(D(value).quantize(D("0.0001"), rounding=ROUND_HALF_UP))


def initialize(path):
    with sqlite3.connect(path) as con:
        con.execute("""
            CREATE TABLE fills (
                sequence_no INTEGER PRIMARY KEY,
                order_no TEXT UNIQUE NOT NULL,
                side TEXT NOT NULL,
                cumulative_qty INTEGER NOT NULL,
                cumulative_notional TEXT NOT NULL
            )
        """)


def record_checkpoint(path, sequence_no, checkpoint):
    order_no = checkpoint["order_no"]
    side = checkpoint["side"]
    qty = int(checkpoint["filled_qty"])
    notional = D(checkpoint["notional_usd"])

    if order_no == "000042873":
        raise ValueError("HISTORICAL_ORDER_REUSE_BLOCKED")

    if side not in ("BUY", "SELL") or qty < 0 or notional < 0:
        raise ValueError("INVALID_CHECKPOINT")

    with sqlite3.connect(path, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        prior = con.execute(
            "SELECT sequence_no, side, cumulative_qty, "
            "cumulative_notional FROM fills WHERE order_no=?",
            (order_no,),
        ).fetchone()

        if prior:
            if prior[0] != sequence_no or prior[1] != side:
                raise ValueError("ORDER_IDENTITY_CHANGED")
            if qty < prior[2] or notional < D(prior[3]):
                raise ValueError("CUMULATIVE_REGRESSION")

        con.execute("""
            INSERT INTO fills VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(order_no) DO UPDATE SET
                cumulative_qty=excluded.cumulative_qty,
                cumulative_notional=excluded.cumulative_notional
        """, (sequence_no, order_no, side, qty, str(notional)))


def replay(path):
    shares = 1
    cost = D("276.73")
    realized = D("0")

    with sqlite3.connect(path) as con:
        rows = con.execute(
            "SELECT sequence_no, order_no, side, "
            "cumulative_qty, cumulative_notional "
            "FROM fills ORDER BY sequence_no"
        ).fetchall()

    events = []

    for seq, order_no, side, qty, notional_text in rows:
        notional = D(notional_text)

        if side == "BUY":
            shares += qty
            cost += notional
        else:
            if qty > shares:
                raise ValueError("SELL_EXCEEDS_POSITION")

            average = cost / shares
            removed_cost = average * qty
            realized += notional - removed_cost
            shares -= qty
            cost -= removed_cost

            if shares == 0:
                cost = D("0")

        events.append({
            "sequence": seq,
            "side": side,
            "shares": shares,
            "average_cost_usd": money(cost / shares) if shares else "0.0000",
            "realized_pnl_usd": money(realized),
        })

    return {
        "shares": shares,
        "total_cost_usd": money(cost),
        "average_cost_usd": money(cost / shares) if shares else "0.0000",
        "realized_pnl_usd": money(realized),
        "events": events,
    }


def checkpoint(db, order_no, side, qty, price):
    apply_snapshots(
        db,
        [{
            "ord_no": order_no,
            "stk_cd": "QQQM",
            "slby_tp_nm": "매수" if side == "BUY" else "매도",
            "cntr_qty": str(qty),
            "cntr_uv": str(price),
        }],
        order_no=order_no,
        order_qty=qty,
        side=side,
        expected_version=-1,
    )
    return read_checkpoint(db, order_no)


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v262_") as td:
        root = Path(td)
        ledger_db = root / "ledger.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"

        initialize(ledger_db)

        # Buy 2 shares at $281.
        cp1 = checkpoint(
            checkpoint_db, "000099991", "BUY", 2, "281.00"
        )
        record_checkpoint(ledger_db, 1, cp1)

        after_buy = replay(ledger_db)
        assert after_buy["shares"] == 3
        assert after_buy["average_cost_usd"] == "279.5767"

        # Sell 1 share at $350.
        cp2 = checkpoint(
            checkpoint_db, "000099992", "SELL", 1, "350.00"
        )
        record_checkpoint(ledger_db, 2, cp2)

        after_sell = replay(ledger_db)
        assert after_sell["shares"] == 2
        assert after_sell["realized_pnl_usd"] == "70.4233"

        # Buy 1 share again at $290.
        cp3 = checkpoint(
            checkpoint_db, "000099993", "BUY", 1, "290.00"
        )
        record_checkpoint(ledger_db, 3, cp3)

        after_rebuy = replay(ledger_db)
        assert after_rebuy["shares"] == 3
        assert after_rebuy["average_cost_usd"] == "283.0511"
        assert after_rebuy["realized_pnl_usd"] == "70.4233"

        # Restart and duplicate recovery.
        record_checkpoint(ledger_db, 1, cp1)
        record_checkpoint(ledger_db, 2, cp2)
        record_checkpoint(ledger_db, 3, cp3)

        repeated = replay(ledger_db)
        assert repeated == after_rebuy

        result = {
            "status": "V262_CHRONOLOGICAL_LEDGER_PASS",
            "after_buy": after_buy,
            "after_sell": after_sell,
            "after_rebuy": after_rebuy,
            "duplicate_recovery_unchanged": repeated == after_rebuy,
            "synthetic_fills_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }

        print(json.dumps(result, indent=2))
        print("V262_PASS")


if __name__ == "__main__":
    audit()
