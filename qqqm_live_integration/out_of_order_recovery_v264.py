"""V264: offline out-of-order and missing execution recovery."""

import json
import tempfile
from pathlib import Path

from interleaved_fills_v263 import (
    initialize,
    record_execution,
    replay,
)


EVENTS = [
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


def validate_sequence(path, expected_count):
    import sqlite3

    with sqlite3.connect(path) as con:
        sequences = [
            row[0]
            for row in con.execute(
                "SELECT sequence_no FROM executions "
                "ORDER BY sequence_no"
            )
        ]

    expected = list(range(1, expected_count + 1))
    missing = sorted(set(expected) - set(sequences))

    if sequences != expected:
        return {
            "status": "BLOCKED_INCOMPLETE_EXECUTION_SEQUENCE",
            "received": sequences,
            "missing": missing,
            "position_finalized": False,
        }

    return {
        "status": "COMPLETE_EXECUTION_SEQUENCE",
        "received": sequences,
        "missing": [],
        "position_finalized": True,
    }


def audit():
    with tempfile.TemporaryDirectory(
        prefix="qqqm_v264_"
    ) as directory:
        db = Path(directory) / "executions.sqlite3"
        initialize(db)

        # Receive events out of order: 1, 3, 5.
        for index in (0, 2, 4):
            record_execution(db, EVENTS[index])

        incomplete = validate_sequence(db, 5)

        assert incomplete["status"] == (
            "BLOCKED_INCOMPLETE_EXECUTION_SEQUENCE"
        )
        assert incomplete["missing"] == [2, 4]
        assert incomplete["position_finalized"] is False

        # Late arrivals: 2 and 4.
        for index in (1, 3):
            record_execution(db, EVENTS[index])

        complete = validate_sequence(db, 5)

        assert complete["status"] == (
            "COMPLETE_EXECUTION_SEQUENCE"
        )
        assert complete["position_finalized"] is True

        # Replay in true execution order, not arrival order.
        position = replay(db)

        assert position["shares"] == 4
        assert position["average_cost_usd"] == "284.6369"
        assert position["realized_pnl_usd"] == "67.8175"

        # Duplicate late delivery must be harmless.
        for event in reversed(EVENTS):
            assert (
                record_execution(db, event)
                == "DUPLICATE_IGNORED"
            )

        repeated = replay(db)
        assert repeated == position

        return {
            "status": "V264_OUT_OF_ORDER_RECOVERY_PASS",
            "incomplete_sequence": incomplete,
            "complete_sequence": complete,
            "final_position": {
                "shares": position["shares"],
                "average_cost_usd": position["average_cost_usd"],
                "realized_pnl_usd": position["realized_pnl_usd"],
            },
            "duplicate_recovery_unchanged": True,
            "sequence_numbers": "SYNTHETIC_ONLY",
            "actual_broker_execution_order_verified": False,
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
    print("V264_PASS")
