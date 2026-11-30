#!/usr/bin/env python3
"""STEP78: Offline order-origin classification tests."""

SEED = {
    "order_id": "000042873",
    "date": "20261105",
    "symbol": "QQQM",
    "side": "BUY",
    "qty": 1,
}

# Simulated locally recorded intent, NOT a real broker order.
TEST_INTENTS = [
    {
        "intent_id": "TEST_INTENT_001",
        "broker_order_ref": "TEST_AUTO_001",
        "date": "20261109",
        "symbol": "QQQM",
        "side": "BUY",
        "qty": 1,
        "status": "ACKNOWLEDGED",
    }
]


def classify(order, intents):
    required = ("order_id", "date", "symbol", "side", "qty")

    if any(k not in order for k in required):
        return "BLOCKED_INCOMPLETE"

    if (
        not str(order["order_id"]).strip()
        or not str(order["date"]).strip()
        or order["symbol"] != "QQQM"
        or order["side"] not in ("BUY", "SELL")
        or type(order["qty"]) is not int
        or order["qty"] <= 0
    ):
        return "BLOCKED_INVALID"

    if order["order_id"] == SEED["order_id"]:
        if all(order[k] == SEED[k] for k in required):
            return "HISTORICAL_SEED"
        return "BLOCKED_CONFLICT"

    matches = [
        i for i in intents
        if i["broker_order_ref"] == order["order_id"]
    ]

    if not matches:
        return "UNKNOWN_REVIEW"

    if len(matches) != 1:
        return "BLOCKED_CONFLICT"

    intent = matches[0]

    if any(
        order[k] != intent[k]
        for k in ("date", "symbol", "side", "qty")
    ):
        return "BLOCKED_CONFLICT"

    if intent["status"] not in (
        "ACKNOWLEDGED", "PARTIAL", "FILLED"
    ):
        return "BLOCKED_UNVERIFIED_INTENT"

    # A local match is not sufficient proof of broker execution.
    return "AUTO_INTENT_MATCH_REVIEW"


def run_test(name, order, expected, intents=None):
    actual = classify(
        order,
        TEST_INTENTS if intents is None else intents
    )
    if actual != expected:
        raise AssertionError(
            f"{name}: expected {expected}, got {actual}"
        )
    print(f"{name}: {actual} - PASS")


def main():
    print("STEP78 | ORDER ORIGIN CLASSIFIER | OFFLINE")

    run_test(
        "TEST 1 HISTORICAL SEED",
        dict(SEED),
        "HISTORICAL_SEED",
    )

    run_test(
        "TEST 2 AUTO INTENT",
        {
            "order_id": "TEST_AUTO_001",
            "date": "20261109",
            "symbol": "QQQM",
            "side": "BUY",
            "qty": 1,
        },
        "AUTO_INTENT_MATCH_REVIEW",
    )

    run_test(
        "TEST 3 UNKNOWN ORDER",
        {
            "order_id": "TEST_UNKNOWN_001",
            "date": "20261109",
            "symbol": "QQQM",
            "side": "BUY",
            "qty": 1,
        },
        "UNKNOWN_REVIEW",
    )

    run_test(
        "TEST 4 SEED COLLISION",
        {
            **SEED,
            "side": "SELL",
        },
        "BLOCKED_CONFLICT",
    )

    run_test(
        "TEST 5 AUTO ORDER CONFLICT",
        {
            "order_id": "TEST_AUTO_001",
            "date": "20261109",
            "symbol": "QQQM",
            "side": "SELL",
            "qty": 1,
        },
        "BLOCKED_CONFLICT",
    )

    run_test(
        "TEST 6 UNVERIFIED INTENT",
        {
            "order_id": "TEST_AUTO_001",
            "date": "20261109",
            "symbol": "QQQM",
            "side": "BUY",
            "qty": 1,
        },
        "BLOCKED_UNVERIFIED_INTENT",
        [
            {
                **TEST_INTENTS[0],
                "status": "PREPARED",
            }
        ],
    )

    run_test(
        "TEST 7 DUPLICATE INTENT",
        {
            "order_id": "TEST_AUTO_001",
            "date": "20261109",
            "symbol": "QQQM",
            "side": "BUY",
            "qty": 1,
        },
        "BLOCKED_CONFLICT",
        TEST_INTENTS * 2,
    )

    print("RESULT: ALL OFFLINE TESTS PASSED")
    print("REAL LEDGER: UNCHANGED")
    print("LIVE ORDERS: DISABLED")
    print("ZERO BROKER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP78 BLOCKED:", type(exc).__name__, str(exc))
        raise SystemExit(1)
