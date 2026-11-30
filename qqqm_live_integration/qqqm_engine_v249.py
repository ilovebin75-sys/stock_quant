"""V249: offline QQQM A/B integration rehearsal. No broker access."""

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from order_journal_v144 import initialize, reserve, JournalBlocked
from kiwoom_transport_v248 import KiwoomTransport


def plan_orders(avg_cost, reference_price):
    avg = Decimal(str(avg_cost))
    ref = Decimal(str(reference_price))

    if not avg.is_finite() or not ref.is_finite():
        raise ValueError("NONFINITE_PRICE")
    if avg <= 1 or ref <= 0:
        raise ValueError("INVALID_PRICE")

    a_price = (ref * Decimal("1.10")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    b_price = (avg - Decimal("1.00")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    return {
        "A": {"side": "BUY", "qty": 1,
              "order_type": "LOC", "price": str(a_price)},
        "B": {"side": "BUY", "qty": 1,
              "order_type": "LIMIT", "price": str(b_price)},
    }


def run_offline(db, trading_day, orders):
    initialize(db)
    transport = KiwoomTransport()
    results = {}

    for slot in ("A", "B"):
        order = orders[slot]

        try:
            key = reserve(
                db,
                trading_day=trading_day,
                slot=slot,
                side="BUY",
                qty=order["qty"],
            )
        except JournalBlocked as exc:
            results[slot] = {
                "status": "BLOCKED",
                "reason": str(exc),
            }
            continue

        response = transport.submit(
            symbol="QQQM",
            side=order["side"],
            qty=order["qty"],
            order_type=order["order_type"],
            price=order["price"],
        )

        results[slot] = {
            "intent_key": key,
            "status": response.status,
            "reason": response.reason,
            "price": order["price"],
            "live_order_sent": response.live_order_sent,
        }

    return results


def audit():
    # Synthetic trading date: this is NOT a live-cycle start.
    trading_day = "20261111"

    orders = plan_orders("276.73", "282.40")

    with tempfile.TemporaryDirectory(prefix="qqqm_v249_") as td:
        db = Path(td) / "integration.sqlite3"

        first = run_offline(db, trading_day, orders)
        second = run_offline(db, trading_day, orders)

        with closing(sqlite3.connect(db)) as con:
            states = con.execute(
                "SELECT slot, state FROM intents ORDER BY slot"
            ).fetchall()

    assert orders["A"]["price"] == "310.64"
    assert orders["B"]["price"] == "275.73"

    assert all(
        first[s]["status"] == "BLOCKED"
        and first[s]["reason"] == "LIVE_TRANSPORT_DISABLED"
        and first[s]["live_order_sent"] is False
        for s in ("A", "B")
    )

    assert all(
        second[s]["reason"] == "DUPLICATE_INTENT_BLOCKED"
        for s in ("A", "B")
    )

    assert states == [
        ("A", "RESERVED"),
        ("B", "RESERVED"),
    ]

    return {
        "status": "V249_OFFLINE_INTEGRATION_PASS",
        "initial_qqqm_shares": 1,
        "initial_average_cost_usd": "276.73",
        "orders": orders,
        "first_run": first,
        "second_run": second,
        "journal_states": states,
        "broker_orders_sent": 0,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
    print("V249_PASS")
