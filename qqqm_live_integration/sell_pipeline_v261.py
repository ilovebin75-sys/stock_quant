"""V261: offline QQQM sell decision-to-position pipeline."""

import json
import tempfile
from pathlib import Path

from strategy_rules_v150 import decide
from durable_checkpoint_v161 import apply_snapshots, read_checkpoint
from position_recovery_v258 import (
    initialize_position_db,
    sync_position,
    calculate_position,
)
from sell_recovery_v259 import (
    initialize_sell_ledger,
    sync_sell,
    position_with_sells,
    row,
)

BUY_NO = "000099991"
SELL_NO = "000099992"


def audit():
    with tempfile.TemporaryDirectory(prefix="qqqm_v261_") as td:
        root = Path(td)
        position_db = root / "position.sqlite3"
        checkpoint_db = root / "checkpoint.sqlite3"
        sell_db = root / "sell.sqlite3"

        initialize_position_db(position_db)
        initialize_sell_ledger(sell_db)

        # Initial 1 QQQM share at $276.73, plus 7 synthetic shares
        # at $280, giving 8 strategy shares.
        apply_snapshots(
            checkpoint_db,
            [row(BUY_NO, "BUY", 7, "280.00")],
            order_no=BUY_NO,
            order_qty=7,
            side="BUY",
            expected_version=-1,
        )
        sync_position(
            position_db,
            read_checkpoint(checkpoint_db, BUY_NO),
        )

        before = calculate_position(position_db)
        assert before["shares"] == 8

        # Completed close $350 triggers +25% take profit.
        # Strong trend: close > EMA60 and EMA20 > EMA60.
        decision = decide(
            shares=before["shares"],
            average_cost_usd=before["average_cost_usd"],
            latest_completed_close_usd="350",
            ema20_usd="330",
            ema60_usd="320",
            cycle_day=10,
            take_profit_already_executed=False,
            available_to_sell=8,
            has_unresolved_orders=False,
        )

        assert decision["signal"] == "TAKE_PROFIT"
        assert decision["qty"] == 2
        assert decision["live_order_eligible"] is False

        # Synthetic fill: sell 2 shares at $350.
        apply_snapshots(
            checkpoint_db,
            [row(SELL_NO, "SELL", 2, "350.00")],
            order_no=SELL_NO,
            order_qty=2,
            side="SELL",
            expected_version=-1,
        )

        sell_checkpoint = read_checkpoint(
            checkpoint_db, SELL_NO
        )
        sync_sell(sell_db, sell_checkpoint)

        after = position_with_sells(
            position_db, sell_db
        )

        assert after["shares"] == 6
        assert after["sold_shares"] == 2

        # Repeated reconciliation must not sell twice.
        sync_sell(sell_db, sell_checkpoint)
        duplicate = position_with_sells(
            position_db, sell_db
        )
        assert duplicate == after

        # Once TP is executed, repeated TP is prohibited.
        repeated_decision = decide(
            shares=after["shares"],
            average_cost_usd=after["average_cost_usd"],
            latest_completed_close_usd="350",
            ema20_usd="330",
            ema60_usd="320",
            cycle_day=10,
            take_profit_already_executed=True,
            available_to_sell=6,
            has_unresolved_orders=False,
        )

        assert repeated_decision["signal"] == "NO_ACTION"
        assert repeated_decision["qty"] == 0

        result = {
            "status": "V261_OFFLINE_SELL_PIPELINE_PASS",
            "before_sell": before,
            "strategy_decision": decision,
            "synthetic_sell_filled_qty": 2,
            "after_sell": after,
            "duplicate_recovery_unchanged": duplicate == after,
            "repeat_take_profit_blocked": True,
            "synthetic_orders_only": True,
            "real_strategy_db_modified": False,
            "broker_orders_sent": 0,
            "live_orders_enabled": False,
            "safe_to_enable_live_orders": False,
        }

        print(json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
        ))
        print("V261_PASS")


if __name__ == "__main__":
    audit()
