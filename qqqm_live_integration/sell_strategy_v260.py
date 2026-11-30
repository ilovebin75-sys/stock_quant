"""V260: QQQM sell strategy integration test, offline only."""

import json
from strategy_rules_v150 import decide, StrategyBlocked


def test_case(
    name,
    shares,
    average_cost,
    completed_close,
    ema20,
    ema60,
    cycle_day,
    expected_signal,
    expected_qty,
    take_profit_executed=False,
):
    result = decide(
        shares=shares,
        average_cost_usd=str(average_cost),
        latest_completed_close_usd=str(completed_close),
        ema20_usd=str(ema20),
        ema60_usd=str(ema60),
        cycle_day=cycle_day,
        take_profit_already_executed=take_profit_executed,
        available_to_sell=shares,
        has_unresolved_orders=False,
    )

    assert result["signal"] == expected_signal, (
        name, result
    )
    assert result["qty"] == expected_qty, (
        name, result
    )
    assert result["live_order_eligible"] is False

    return {
        "case": name,
        "shares": shares,
        "completed_close": str(completed_close),
        "cycle_day": cycle_day,
        "signal": result["signal"],
        "reason": result["reason"],
        "sell_qty": result["qty"],
        "passed": True,
    }


def blocked_case(name, **kwargs):
    try:
        decide(**kwargs)
    except StrategyBlocked as exc:
        return {
            "case": name,
            "blocked": True,
            "reason": str(exc),
        }

    raise AssertionError(name + "_NOT_BLOCKED")


def audit():
    cases = [
        # +25%, strong trend -> 25% sell.
        test_case(
            "TAKE_PROFIT_STRONG_TREND",
            8, 280, 350, 330, 320, 10,
            "TAKE_PROFIT", 2,
        ),

        # +25%, weak trend -> 50% sell.
        test_case(
            "TAKE_PROFIT_WEAK_TREND",
            8, 280, 350, 310, 320, 10,
            "TAKE_PROFIT", 4,
        ),

        # Cycle day 40 without take profit -> 25%.
        test_case(
            "CYCLE_END",
            8, 280, 300, 290, 285, 40,
            "CYCLE_END", 2,
        ),

        # One share: floor(25%) = zero.
        test_case(
            "ONE_SHARE_ZERO_SELL",
            1, 276.73, 350, 330, 320, 10,
            "NO_ACTION", 0,
        ),

        # No repeat take-profit.
        test_case(
            "TAKE_PROFIT_ALREADY_EXECUTED",
            8, 280, 350, 330, 320, 10,
            "NO_ACTION", 0,
            take_profit_executed=True,
        ),

        # At day 40, TP has priority.
        test_case(
            "DAY40_TAKE_PROFIT_PRIORITY",
            8, 280, 350, 330, 320, 40,
            "TAKE_PROFIT", 2,
        ),
    ]

    common = {
        "shares": 8,
        "average_cost_usd": "280",
        "latest_completed_close_usd": "350",
        "ema20_usd": "330",
        "ema60_usd": "320",
        "cycle_day": 10,
        "take_profit_already_executed": False,
        "available_to_sell": 8,
        "has_unresolved_orders": False,
    }

    blocked = [
        blocked_case(
            "UNRESOLVED_ORDERS",
            **dict(
                common,
                has_unresolved_orders=True,
            ),
        ),
        blocked_case(
            "INSUFFICIENT_AVAILABLE_SHARES",
            **dict(
                common,
                available_to_sell=7,
            ),
        ),
        blocked_case(
            "INVALID_CYCLE_DAY",
            **dict(
                common,
                cycle_day=41,
            ),
        ),
    ]

    result = {
        "status": "V260_SELL_STRATEGY_PASS",
        "passed_strategy_cases": len(cases),
        "passed_safety_blocks": len(blocked),
        "cases": cases,
        "safety_blocks": blocked,
        "broker_orders_sent": 0,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }

    print(json.dumps(
        result,
        indent=2,
        ensure_ascii=False,
    ))
    print("V260_PASS")


if __name__ == "__main__":
    audit()
