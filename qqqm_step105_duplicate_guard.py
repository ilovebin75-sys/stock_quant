#!/usr/bin/env python3
"""STEP105: QQQM duplicate-order guard. READ ONLY."""

import sqlite3
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

DB = Path("qqqm_state/cycle_ledger.sqlite3")
NY = ZoneInfo("America/New_York")

def main():
    today = datetime.now(NY).date().isoformat()

    con = sqlite3.connect(
        f"file:{DB.resolve()}?mode=ro",
        uri=True
    )

    try:
        meta = dict(con.execute(
            "SELECT key,value FROM meta"
        ))

        intents = con.execute("""
            SELECT bucket, side, status, COUNT(*)
            FROM live_order_intents
            WHERE trade_date = ?
            GROUP BY bucket, side, status
        """, (today,)).fetchall()

        fills = con.execute("""
            SELECT bucket, side, COALESCE(SUM(qty),0)
            FROM fills
            WHERE day = ?
            GROUP BY bucket, side
        """, (today,)).fetchall()

    finally:
        con.close()

    if meta.get("symbol") != "QQQM":
        raise SystemExit("BLOCKED: invalid symbol")

    if meta.get("profile") != "quant_bin":
        raise SystemExit("BLOCKED: invalid profile")

    print("STEP105 | DUPLICATE ORDER GUARD")
    print("NY TRADE DATE:", today)
    print("CYCLE:", meta.get("cycle_number"))
    print("DAY:", meta.get("cycle_day"))

    print("ORDER INTENTS:")
    for row in intents:
        print(row)

    print("RECORDED FILLS:")
    for row in fills:
        print(row)

    # This is deliberately conservative:
    # any existing intent blocks a repeated order.
    def bucket_blocked(bucket, side):
        existing_intent = any(
            b == bucket and s == side
            for b, s, status, count in intents
        )
        existing_fill = any(
            b == bucket and s == side and qty > 0
            for b, s, qty in fills
        )
        return existing_intent or existing_fill

    a_blocked = bucket_blocked("A", "BUY")
    b_blocked = bucket_blocked("B", "BUY")

    any_sell = any(
        side == "SELL"
        for bucket, side, status, count in intents
    ) or any(
        side == "SELL" and qty > 0
        for bucket, side, qty in fills
    )

    print("A DUPLICATE:", "BLOCKED" if a_blocked else "NOT DETECTED")
    print("B DUPLICATE:", "BLOCKED" if b_blocked else "NOT DETECTED")
    print("SELL DUPLICATE:", "BLOCKED" if any_sell else "NOT DETECTED")

    print("BROKER RECONCILIATION: NOT VERIFIED")
    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDERS SENT: 0")
    print("LEDGER WRITES: 0")

if __name__ == "__main__":
    main()
