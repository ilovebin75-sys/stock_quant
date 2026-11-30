"""V255: V252 evidence + V161 durable checkpoint, offline only."""

import json
import tempfile
from pathlib import Path

from order_recovery_v252 import reconcile
from durable_checkpoint_v161 import (
    apply_snapshots,
    read_checkpoint,
    CheckpointBlocked,
)


ORDER_NO = "000099991"
TRADING_DAY = "20261111"


def evidence(cumulative_qty, average_price):
    intent = {
        "broker_order_no": ORDER_NO,
        "trading_day": TRADING_DAY,
        "side": "BUY",
        "qty": 2,
    }

    row = {
        "ord_no": ORDER_NO,
        "stk_cd": "QQQM",
        "ord_dt": TRADING_DAY,
        "slby_tp_nm": "매수",
        "ord_qty": "2",
        "cntr_qty": str(cumulative_qty),
        "ord_remnq": str(2 - cumulative_qty),
        "cncl_qty": "0",
        "cntr_uv": str(average_price),
    }

    result = reconcile(intent, row, dict(row))

    if result["authenticated_ack"]:
        raise AssertionError("UNEXPECTED_AUTHENTICATED_ACK")

    return result, row


def checkpoint_summary(result):
    return {
        "status": result["status"],
        "version": result["version"],
        "filled_qty": result["filled_qty"],
        "notional_usd": result["notional_usd"],
        "new_deltas": result["new_deltas"],
    }


def audit():
    with tempfile.TemporaryDirectory(
        prefix="qqqm_v255_"
    ) as directory:

        db = Path(directory) / "checkpoint.sqlite3"

        partial, row1 = evidence(1, "280.00")
        completed, row2 = evidence(2, "281.00")

        assert partial["provisional_state"] == "PARTIAL"
        assert completed["provisional_state"] == "FILLED"

        # First partial fill: 1 share at $280.
        first = apply_snapshots(
            db,
            [row1],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=-1,
        )

        assert first["filled_qty"] == 1
        assert first["version"] == 0
        assert len(first["new_deltas"]) == 1
        assert first["new_deltas"][0]["delta_qty"] == 1

        # Reopen checkpoint after simulated restart.
        persisted1 = read_checkpoint(db, ORDER_NO)
        assert persisted1["filled_qty"] == 1
        assert persisted1["version"] == 0

        # Duplicate broker snapshot must not add another share.
        duplicate1 = apply_snapshots(
            db,
            [row1],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=persisted1["version"],
        )

        assert duplicate1["status"] == "UNCHANGED_DUPLICATE_SNAPSHOT"
        assert duplicate1["new_deltas"] == []

        # Later cumulative fill: 2 shares, average $281.
        # Total notional $562; new fill notional $282.
        persisted2 = read_checkpoint(db, ORDER_NO)

        second = apply_snapshots(
            db,
            [row2],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=persisted2["version"],
        )

        assert second["filled_qty"] == 2
        assert second["version"] == 1
        assert len(second["new_deltas"]) == 1
        assert second["new_deltas"][0]["delta_qty"] == 1
        assert second["new_deltas"][0]["delta_notional_usd"] == "282.00"

        # Repeating the completed snapshot must be idempotent.
        persisted3 = read_checkpoint(db, ORDER_NO)

        duplicate2 = apply_snapshots(
            db,
            [row2],
            order_no=ORDER_NO,
            order_qty=2,
            side="BUY",
            expected_version=persisted3["version"],
        )

        assert duplicate2["status"] == "UNCHANGED_DUPLICATE_SNAPSHOT"
        assert duplicate2["new_deltas"] == []

        final = read_checkpoint(db, ORDER_NO)

        assert final["filled_qty"] == 2
        assert final["notional_usd"] == "562.00"
        assert final["version"] == 1

        # Stale writer must be rejected.
        stale_version_blocked = False
        try:
            apply_snapshots(
                db,
                [row2],
                order_no=ORDER_NO,
                order_qty=2,
                side="BUY",
                expected_version=0,
            )
        except CheckpointBlocked as exc:
            stale_version_blocked = (
                str(exc) == "STALE_CHECKPOINT_VERSION"
            )

        assert stale_version_blocked

        return {
            "status": "V255_EXISTING_CHECKPOINT_INTEGRATION_PASS",
            "first_partial": checkpoint_summary(first),
            "duplicate_partial": checkpoint_summary(duplicate1),
            "completed": checkpoint_summary(second),
            "duplicate_completed": checkpoint_summary(duplicate2),
            "final_checkpoint": final,
            "stale_version_blocked": stale_version_blocked,
            "authenticated_broker_ack": False,
            "real_broker_fills_verified": False,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2, ensure_ascii=False))
    print("V255_PASS")
