#!/usr/bin/env python3
"""STEP108: Atomic order-intent reservation, isolated test DB only."""

import argparse
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "qqqm_state/step108_test_intents.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS order_intents (
    intent_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    cycle_number INTEGER NOT NULL,
    bucket TEXT NOT NULL,
    side TEXT NOT NULL,
    qty INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    UNIQUE(trade_date, cycle_number, bucket, side)
);
"""

def reserve(con, trade_date, cycle, bucket, side, qty):
    if bucket not in ("A", "B"):
        raise ValueError("Invalid bucket")
    if side != "BUY" or qty != 1:
        raise ValueError("STEP108 supports BUY 1 share only")

    now = datetime.now(timezone.utc).isoformat()
    intent_id = str(uuid.uuid4())

    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("""
            INSERT INTO order_intents
            (intent_id, trade_date, cycle_number,
             bucket, side, qty, status, created_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            intent_id, trade_date, cycle,
            bucket, side, qty, "RESERVED", now
        ))
        con.commit()
        return "RESERVED"
    except sqlite3.IntegrityError:
        con.rollback()
        return "DUPLICATE_BLOCKED"
    except Exception:
        con.rollback()
        raise

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["test", "show"]
    )
    args = parser.parse_args()

    DB.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB, timeout=10) as con:
        con.execute(SCHEMA)

        if args.action == "test":
            # Fixed historical date: never a live trading date.
            day = "2026-11-05"

            print("A FIRST:",
                  reserve(con, day, 1, "A", "BUY", 1))
            print("A REPEAT:",
                  reserve(con, day, 1, "A", "BUY", 1))
            print("B FIRST:",
                  reserve(con, day, 1, "B", "BUY", 1))
            print("B REPEAT:",
                  reserve(con, day, 1, "B", "BUY", 1))

        rows = con.execute("""
            SELECT trade_date, cycle_number,
                   bucket, side, qty, status
            FROM order_intents
            ORDER BY bucket
        """).fetchall()

        print("STEP108 | ORDER INTENT TEST")
        print("TEST DB:", DB)
        for row in rows:
            print(row)
        print("LIVE LEDGER CHANGES: 0")
        print("BROKER ORDERS SENT: 0")
        print("LIVE EXECUTION: BLOCKED")

if __name__ == "__main__":
    main()
