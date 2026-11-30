"""V250: pure strategy integration. No broker calls or DB writes."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from buy_scheduler_v151 import plan_buys
from strategy_rules_v150 import decide


def audit():
    # Historical session used only for deterministic testing.
    now = datetime(
        2026, 11, 11, 15, 30,
        tzinfo=ZoneInfo("America/New_York")
    )

    buy = plan_buys(
        avg_cost_usd="276.73",
        reference_price_usd="282.40",
        now=now,
        first_live_date="2026-11-11",
        a_order_exists=False,
        b_order_exists=False,
        unresolved_orders=False,
        cash_verified=True,
        broker_order_type_verified=True,
    )

    assert buy["cycle_day"] == 1
    assert buy["a"]["reference_limit_usd"] == "310.64"
    assert buy["b"]["limit_usd"] == "275.73"
    assert buy["submission_allowed"] is False

    strong = decide(
        shares=8,
        average_cost_usd="276.73",
        latest_completed_close_usd="350",
        ema20_usd="340",
        ema60_usd="320",
        cycle_day=20,
        take_profit_already_executed=False,
        available_to_sell=8,
        has_unresolved_orders=False,
    )

    weak = decide(
        shares=8,
        average_cost_usd="276.73",
        latest_completed_close_usd="350",
        ema20_usd="310",
        ema60_usd="320",
        cycle_day=20,
        take_profit_already_executed=False,
        available_to_sell=8,
        has_unresolved_orders=False,
    )

    cycle_end = decide(
        shares=8,
        average_cost_usd="276.73",
        latest_completed_close_usd="300",
        ema20_usd="290",
        ema60_usd="295",
        cycle_day=40,
        take_profit_already_executed=False,
        available_to_sell=8,
        has_unresolved_orders=False,
    )

    one_share = decide(
        shares=1,
        average_cost_usd="276.73",
        latest_completed_close_usd="350",
        ema20_usd="340",
        ema60_usd="320",
        cycle_day=20,
        take_profit_already_executed=False,
        available_to_sell=1,
        has_unresolved_orders=False,
    )

    assert strong["qty"] == 2
    assert weak["qty"] == 4
    assert cycle_end["qty"] == 2
    assert one_share["qty"] == 0

    return {
        "status": "V250_OFFLINE_STRATEGY_PASS",
        "cycle_day": buy["cycle_day"],
        "a_loc_limit": buy["a"]["reference_limit_usd"],
        "b_limit": buy["b"]["limit_usd"],
        "strong_trend_sell_qty_of_8": strong["qty"],
        "weak_trend_sell_qty_of_8": weak["qty"],
        "cycle_end_sell_qty_of_8": cycle_end["qty"],
        "take_profit_sell_qty_of_1": one_share["qty"],
        "submission_allowed": buy["submission_allowed"],
        "broker_orders_sent": 0,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V250_PASS")
