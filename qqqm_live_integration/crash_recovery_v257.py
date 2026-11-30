"""V257: offline crash recovery across checkpoint and journal databases."""

import json
import sqlite3
import tempfile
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


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v257_") as td:
        root = Path(td)
        journal_db = root / "journal.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"

        initialize(journal_db)

        key = reserve(
            journal_db,
            trading_day=DAY,
            slot="A",
            side="BUY",
            qty=2,
        )

        # Synthetic ACK only. No actual broker order.
        with sqlite3.connect(journal_db) as con:
            con.execute(
                "UPDATE intents SET broker_order_no=?, state='ACKED' "
                "WHERE intent_key=?",
                (ORDER_NO, key),
            )

        # Stage 1: checkpoint committed, then process crashes
        # before journal update.
        apply_snapshots(
            checkpoint_db,
            [snapshot(1, "280.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=-1,
        )

        before = read_intent(journal_db, key)
        assert before["filled_qty"] == 0
        assert before["state"] == "ACKED"

        # Stage 2: simulated restart; recover journal from
        # previously committed checkpoint.
        cp = read_checkpoint(checkpoint_db, ORDER_NO)

        recovered = update_intent_from_checkpoint(
            journal_db, key, cp
        )

        assert recovered["newly_reflected_qty"] == 1
        assert recovered["state"] == "PARTIAL"

        # Repeating recovery must be idempotent.
        duplicate = update_intent_from_checkpoint(
            journal_db, key, cp
        )

        assert duplicate["newly_reflected_qty"] == 0

        # Stage 3: additional cumulative fill, then another crash.
        apply_snapshots(
            checkpoint_db,
            [snapshot(2, "281.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=0,
        )

        before_second_recovery = read_intent(journal_db, key)
        assert before_second_recovery["filled_qty"] == 1

        cp2 = read_checkpoint(checkpoint_db, ORDER_NO)

        recovered2 = update_intent_from_checkpoint(
            journal_db, key, cp2
        )

        assert recovered2["newly_reflected_qty"] == 1
        assert recovered2["state"] == "FILLED"

        final = read_intent(journal_db, key)
        assert final["filled_qty"] == 2

        return {
            "status": "V257_OFFLINE_CRASH_RECOVERY_PASS",
            "first_crash": {
                "checkpoint_filled_qty": 1,
                "journal_filled_qty": before["filled_qty"],
            },
            "first_recovery": recovered,
            "duplicate_recovery": duplicate,
            "second_recovery": recovered2,
            "final_journal_state": final["state"],
            "final_filled_qty": final["filled_qty"],
            "synthetic_ack_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V257_PASS")
