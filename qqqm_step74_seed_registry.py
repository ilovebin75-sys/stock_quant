#!/usr/bin/env python3
"""STEP74: Register the previously reconciled seed order, idempotently."""

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
ORDER_ID = "000042873"
SYMBOL = "QQQM"
TRADE_DATE = "20261105"
QTY = 1
PRICE = Decimal("276.7300")


def main():
    print("STEP74 | HISTORICAL SEED REGISTRY")
    print("BROKER ORDER:", ORDER_ID)

    if not DB.is_file():
        raise RuntimeError("Ledger database not found")

    con = sqlite3.connect(str(DB), timeout=10)
    con.row_factory = sqlite3.Row

    try:
        con.execute("BEGIN IMMEDIATE")

        meta = {
            row["key"]: row["value"]
            for row in con.execute("SELECT key, value FROM meta")
        }

        if meta.get("symbol") != SYMBOL:
            raise RuntimeError("Unexpected symbol")
        if meta.get("execution") != "BLOCKED":
            raise RuntimeError("Execution must remain BLOCKED")
        if meta.get("cycle_number") != "1":
            raise RuntimeError("Unexpected cycle number")
        if meta.get("cycle_day") != "0":
            raise RuntimeError("Unexpected cycle day")
        if meta.get("shares") != "1":
            raise RuntimeError("Unexpected holdings")
        if Decimal(meta.get("total_cost", "0")) != PRICE:
            raise RuntimeError("Unexpected total cost")
        if meta.get("pending_reconciliation") != "NO":
            raise RuntimeError("Reconciliation pending")

        fills = con.execute(
            "SELECT fill_id, day, side, bucket, qty, "
            "price, cycle_number FROM fills"
        ).fetchall()

        if len(fills) != 1:
            raise RuntimeError("Expected exactly one seed fill")

        seed = fills[0]

        if (
            str(seed["side"]).upper() != "BUY"
            or int(seed["qty"]) != QTY
            or Decimal(str(seed["price"])) != PRICE
            or int(seed["cycle_number"]) != 0
            or str(seed["bucket"]).upper() != "SEED"
            or str(seed["day"]) != "2026-11-05"
            or str(seed["fill_id"]) != "SEED_20261105_QQQM_1_2767300"
        ):
            raise RuntimeError("Seed fill mismatch")

        if con.execute(
            "SELECT COUNT(*) FROM live_order_intents"
        ).fetchone()[0] != 0:
            raise RuntimeError("Unexpected live order intents")

        if con.execute(
            "SELECT COUNT(*) FROM broker_fill_events"
        ).fetchone()[0] != 0:
            raise RuntimeError("Unexpected broker fill events")

        con.execute("""
            CREATE TABLE IF NOT EXISTS historical_seed_orders (
                broker_order_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                side TEXT NOT NULL,
                qty INTEGER NOT NULL,
                price TEXT NOT NULL,
                seed_fill_id TEXT NOT NULL UNIQUE,
                verified_source TEXT NOT NULL,
                recorded_utc TEXT NOT NULL
            )
        """)

        existing = con.execute(
            "SELECT * FROM historical_seed_orders "
            "WHERE broker_order_id = ?",
            (ORDER_ID,)
        ).fetchone()

        expected = (
            ORDER_ID, SYMBOL, TRADE_DATE, "BUY",
            QTY, PRICE, str(seed["fill_id"])
        )

        if existing:
            actual = (
                existing["broker_order_id"],
                existing["symbol"],
                existing["trade_date"],
                existing["side"],
                int(existing["qty"]),
                Decimal(existing["price"]),
                existing["seed_fill_id"]
            )

            if actual != expected:
                raise RuntimeError("Registered order mismatch")

            result = "ALREADY REGISTERED - NO DUPLICATE"

        else:
            con.execute("""
                INSERT INTO historical_seed_orders (
                    broker_order_id, symbol, trade_date,
                    side, qty, price, seed_fill_id,
                    verified_source, recorded_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ORDER_ID, SYMBOL, TRADE_DATE,
                "BUY", QTY, str(PRICE),
                str(seed["fill_id"]),
                "STEP73_DAILY_AND_PERIOD_MATCH",
                datetime.now(timezone.utc).isoformat()
            ))

            result = "REGISTERED ONCE"

        con.commit()

        print("RESULT:", result)
        print("SEED:", "BUY 1 @ 276.73")
        print("LEDGER:", "1 SHARE | DAY 0")
        print("ORDER: BLOCKED")
        print("NO BROKER ORDER CALLS")
        print("NO HOLDINGS OR COST CHANGES")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP74 BLOCKED:", str(exc))
        raise SystemExit(1)
