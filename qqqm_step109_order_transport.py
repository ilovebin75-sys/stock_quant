#!/usr/bin/env python3
"""STEP109: Fail-closed QQQM order transport test."""

import argparse
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "qqqm_state/step109_transport_test.sqlite3"

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def initialize(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS order_intents (
            intent_id TEXT PRIMARY KEY,
            trade_date TEXT NOT NULL,
            cycle_number INTEGER NOT NULL,
            bucket TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            order_type TEXT NOT NULL,
            limit_price TEXT NOT NULL,
            status TEXT NOT NULL,
            broker_order_ref TEXT,
            created_utc TEXT NOT NULL,
            updated_utc TEXT NOT NULL,
            UNIQUE(trade_date, cycle_number, bucket, side)
        )
    """)

def reserve(con, day, cycle, bucket, order_type, price):
    con.execute("BEGIN IMMEDIATE")
    try:
        intent_id = str(uuid.uuid4())
        now = utc_now()
        con.execute("""
            INSERT INTO order_intents (
                intent_id, trade_date, cycle_number,
                bucket, side, qty, order_type,
                limit_price, status, created_utc, updated_utc
            ) VALUES (?, ?, ?, ?, 'BUY', 1, ?, ?,
                      'RESERVED', ?, ?)
        """, (
            intent_id, day, cycle, bucket,
            order_type, price, now, now
        ))
        con.commit()
        return intent_id
    except sqlite3.IntegrityError:
        con.rollback()
        return None
    except Exception:
        con.rollback()
        raise

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--test-date", default="2026-11-09"
    )
    parser.add_argument(
        "--bucket", choices=["A", "B"], required=True
    )
    parser.add_argument(
        "--price", required=True
    )
    args = parser.parse_args()

    from decimal import Decimal
    price = Decimal(args.price)

    if not price.is_finite() or price <= 0:
        raise SystemExit("BLOCKED: invalid price")

    order_type = "loc" if args.bucket == "A" else "limit"

    DB.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB, timeout=15) as con:
        initialize(con)

        intent_id = reserve(
            con,
            args.test_date,
            1,
            args.bucket,
            order_type,
            str(price),
        )

    print("STEP109 | ORDER TRANSPORT TEST")
    print("SYMBOL: QQQM")
    print("BUCKET:", args.bucket)
    print("ORDER TYPE:", order_type)
    print("LIMIT PRICE:", price)

    if intent_id is None:
        print("RESULT: DUPLICATE_BLOCKED")
    else:
        print("RESULT: INTENT_RESERVED")
        print("INTENT ID:", intent_id)

    print("BROKER SUBMISSION: DISABLED")
    print("BROKER ORDERS SENT: 0")
    print("LIVE STRATEGY LEDGER: UNCHANGED")
    print("LIVE EXECUTION: BLOCKED")

if __name__ == "__main__":
    main()
