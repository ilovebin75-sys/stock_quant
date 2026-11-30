#!/usr/bin/env python3
"""STEP101: QQQM A/B strategy integration preview. No orders."""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from qqqm_step48_strategy_engine import plan

BASE = Path(__file__).resolve().parent
DB = BASE / "qqqm_state/cycle_ledger.sqlite3"

def main():
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:
        meta = dict(con.execute("SELECT key,value FROM meta"))

    if meta.get("symbol") != "QQQM":
        raise SystemExit("BLOCKED: unexpected symbol")

    if meta.get("profile") != "quant_bin":
        raise SystemExit("BLOCKED: unexpected profile")

    if meta.get("execution") != "BLOCKED":
        raise SystemExit("BLOCKED: unexpected execution state")

    shares = int(meta["shares"])
    total_cost = Decimal(meta["total_cost"])
    avg = total_cost / shares if shares else None

    # Preview DAY1 only. Never modify the actual ledger.
    preview_meta = dict(meta)
    preview_meta["cycle_day"] = "1"

    # Illustrative prices, NOT live broker quotes.
    snapshot = {
        "symbol": "QQQM",
        "price": "270.00",
        "prior_completed_close": "275.00",
        "prior_completed_ema20": "274.00",
        "prior_completed_ema60": "272.00",
        "assumed_buying_power_usd": "1000.00"
    }

    result = plan(preview_meta, shares, avg, snapshot)

    print("STEP101 | QQQM STRATEGY PREVIEW")
    print("MODE: SIMULATED DAY1")
    print("LIVE ORDERS: DISABLED")
    print("CURRENT REAL DAY:", meta["cycle_day"])
    print("PREVIEW DAY:", preview_meta["cycle_day"])
    print("EXISTING SHARES:", shares)
    print("AVERAGE COST:", avg)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("ORDERS SENT: 0")
    print("LEDGER CHANGES: 0")

if __name__ == "__main__":
    main()
