"""V256: isolated intent-to-checkpoint reconciliation rehearsal."""

import json
import sqlite3
import tempfile
from pathlib import Path

from order_journal_v144 import initialize, reserve
from durable_checkpoint_v161 import apply_snapshots, read_checkpoint


ORDER_NO = "000099991"
DAY = "20261111"


def snapshot(qty, average):
    return {
        "ord_no": ORDER_NO,
        "stk_cd": "QQQM",
        "slby_tp_nm": "매수",
        "cntr_qty": str(qty),
        "cntr_uv": str(average),
    }


def read_intent(db, key):
    with sqlite3.connect(db) as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT * FROM intents WHERE intent_key=?",
            (key,),
        ).fetchone()
        return dict(row) if row else None


def update_intent_from_checkpoint(db, key, checkpoint):
    with sqlite3.connect(db, timeout=5) as con:
        con.execute("BEGIN IMMEDIATE")

        row = con.execute(
            "SELECT broker_order_no, qty, filled_qty, state "
            "FROM intents WHERE intent_key=?",
            (key,),
        ).fetchone()

        if row is None:
            raise ValueError("INTENT_NOT_FOUND")

        order_no, order_qty, prior_filled, state = row

        if order_no != checkpoint["order_no"]:
            raise ValueError("ORDER_NO_MISMATCH")

        if int(order_qty) != int(checkpoint["order_qty"]):
            raise ValueError("ORDER_QTY_MISMATCH")

        filled = int(checkpoint["filled_qty"])

        if filled < int(prior_filled):
            raise ValueError("FILL_REGRESSION")

        if filled > int(order_qty):
            raise ValueError("OVERFILL")

        if state not in ("ACKED", "PARTIAL", "FILLED"):
            raise ValueError("INTENT_STATE_NOT_RECONCILABLE")

        new_state = (
            "FILLED" if filled == int(order_qty) else
            "PARTIAL" if filled > 0 else "ACKED"
        )

        con.execute(
            "UPDATE intents SET filled_qty=?, state=? "
            "WHERE intent_key=?",
            (filled, new_state, key),
        )

        return {
            "state": new_state,
            "filled_qty": filled,
            "newly_reflected_qty": filled - int(prior_filled),
        }


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v256_") as td:
        root = Path(td)
        journal_db = root / "journal.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"

        initialize(journal_db)

        # Isolated synthetic intent; no actual broker ACK.
        key = reserve(
            journal_db,
            trading_day=DAY,
            slot="A",
            side="BUY",
            qty=2,
        )

        # Simulated ACK association. NEVER use for live orders.
        with sqlite3.connect(journal_db) as con:
            con.execute(
                "UPDATE intents "
                "SET broker_order_no=?, state='ACKED' "
                "WHERE intent_key=?",
                (ORDER_NO, key),
            )

        first_cp = apply_snapshots(
            checkpoint_db,
            [snapshot(1, "280.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=-1,
        )

        first = update_intent_from_checkpoint(
            journal_db,
            key,
            read_checkpoint(checkpoint_db, ORDER_NO),
        )

        duplicate = update_intent_from_checkpoint(
            journal_db,
            key,
            read_checkpoint(checkpoint_db, ORDER_NO),
        )

        second_cp = apply_snapshots(
            checkpoint_db,
            [snapshot(2, "281.00")],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=0,
        )

        second = update_intent_from_checkpoint(
            journal_db,
            key,
            read_checkpoint(checkpoint_db, ORDER_NO),
        )

        final = read_intent(journal_db, key)

        assert first["newly_reflected_qty"] == 1
        assert duplicate["newly_reflected_qty"] == 0
        assert second["newly_reflected_qty"] == 1
        assert final["filled_qty"] == 2
        assert final["state"] == "FILLED"

        return {
            "status": "V256_OFFLINE_JOURNAL_CHECKPOINT_PASS",
            "intent_key": key,
            "first_partial": first,
            "duplicate_partial": duplicate,
            "completed": second,
            "final_state": final["state"],
            "final_filled_qty": final["filled_qty"],
            "synthetic_ack_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V256_PASS")
