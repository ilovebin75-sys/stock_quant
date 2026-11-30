"""V253: offline durable fill checkpoint and restart rehearsal."""

import json
import sqlite3
import tempfile
from pathlib import Path

from order_recovery_v252 import reconcile


def save_snapshot(db, result):
    if result["status"] != "RECONCILED_EVIDENCE_ONLY":
        raise ValueError("INVALID_EVIDENCE")

    if result["authenticated_ack"]:
        raise ValueError("UNEXPECTED_AUTHENTICATION")

    order_no = result["broker_order_no"]
    filled = result["filled_qty"]

    with sqlite3.connect(db, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        con.execute("""
            CREATE TABLE IF NOT EXISTS offline_checkpoints (
                order_no TEXT PRIMARY KEY,
                filled_qty INTEGER NOT NULL,
                version INTEGER NOT NULL
            )
        """)

        row = con.execute(
            "SELECT filled_qty, version "
            "FROM offline_checkpoints WHERE order_no=?",
            (order_no,),
        ).fetchone()

        if row is None:
            con.execute(
                "INSERT INTO offline_checkpoints VALUES (?, ?, 0)",
                (order_no, filled),
            )
            delta = filled
            version = 0

        else:
            previous, version = row

            if filled < previous:
                raise ValueError("FILL_REGRESSION_BLOCKED")

            delta = filled - previous

            if delta:
                con.execute(
                    "UPDATE offline_checkpoints "
                    "SET filled_qty=?, version=version+1 "
                    "WHERE order_no=?",
                    (filled, order_no),
                )
                version += 1

    return {
        "filled_qty": filled,
        "new_delta": delta,
        "version": version,
        "offline_evidence_only": True,
    }


def broker_rows(filled):
    order = {
        "ord_no": "000099991",
        "stk_cd": "QQQM",
        "ord_dt": "20261111",
        "slby_tp_nm": "매수",
        "ord_qty": "2",
        "cntr_qty": str(filled),
        "ord_remnq": str(2 - filled),
        "cncl_qty": "0",
    }
    return order, dict(order)


def main():
    intent = {
        "broker_order_no": "000099991",
        "trading_day": "20261111",
        "side": "BUY",
        "qty": 2,
    }

    with tempfile.TemporaryDirectory(
        prefix="qqqm_v253_"
    ) as directory:

        db = Path(directory) / "checkpoint.sqlite3"

        order, fill = broker_rows(1)
        partial = reconcile(intent, order, fill)

        first = save_snapshot(db, partial)

        # Simulate restart: reopen the same persistent database.
        second = save_snapshot(db, partial)

        order, fill = broker_rows(2)
        completed = reconcile(intent, order, fill)
        third = save_snapshot(db, completed)

        fourth = save_snapshot(db, completed)

        with sqlite3.connect(db) as con:
            stored = con.execute(
                "SELECT filled_qty, version "
                "FROM offline_checkpoints "
                "WHERE order_no='000099991'"
            ).fetchone()

        assert first["new_delta"] == 1
        assert second["new_delta"] == 0
        assert third["new_delta"] == 1
        assert fourth["new_delta"] == 0
        assert stored == (2, 1)

        result = {
            "status": "V253_OFFLINE_CHECKPOINT_PASS",
            "first_partial_fill": first,
            "after_restart_duplicate": second,
            "completed_fill": third,
            "duplicate_completed_fill": fourth,
            "stored_checkpoint": {
                "filled_qty": stored[0],
                "version": stored[1],
            },
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }

        print(json.dumps(result, indent=2))
        print("V253_PASS")


if __name__ == "__main__":
    main()
