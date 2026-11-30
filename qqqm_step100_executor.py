#!/usr/bin/env python3
"""QQQM A/B executor foundation. No real brokerage orders."""

import json
import sqlite3
import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
DB = BASE / "qqqm_state/cycle_ledger.sqlite3"
CONTROL = BASE / "qqqm_state/qqqm_control.json"
LOG = BASE / "qqqm_state/step100_executor.jsonl"
NY = ZoneInfo("America/New_York")

def main():
    now = dt.datetime.now(NY)

    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:
        meta = dict(con.execute("SELECT key,value FROM meta"))

    control = json.loads(CONTROL.read_text(encoding="utf-8"))

    reasons = []

    if meta.get("symbol") != "QQQM":
        reasons.append("INVALID_SYMBOL")

    if meta.get("profile") != "quant_bin":
        reasons.append("INVALID_PROFILE")

    if meta.get("execution") != "BLOCKED":
        reasons.append("UNEXPECTED_EXECUTION_FLAG")

    if control.get("mode") != "STOPPED":
        reasons.append("CONTROL_NOT_STOPPED")

    if meta.get("pending_reconciliation") != "NO":
        reasons.append("RECONCILIATION_PENDING")

    if meta.get("cycle_day") == "0":
        reasons.append("DAY1_NOT_STARTED")

    reasons.extend([
        "LIVE_QUOTE_NOT_VERIFIED",
        "BROKER_ORDERABLE_NOT_VERIFIED",
        "OPEN_ORDERS_NOT_VERIFIED",
        "FILL_RECONCILIATION_NOT_VERIFIED",
        "NO_LIVE_ORDER_TRANSPORT"
    ])

    record = {
        "time_ny": now.isoformat(),
        "symbol": "QQQM",
        "cycle_number": meta.get("cycle_number"),
        "cycle_day": meta.get("cycle_day"),
        "shares": meta.get("shares"),
        "total_cost": meta.get("total_cost"),
        "status": "BLOCKED",
        "reasons": reasons,
        "orders_sent": 0
    }

    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print("STEP100 | QQQM A/B EXECUTOR")
    print("TIME NY:", record["time_ny"])
    print("CYCLE:", record["cycle_number"], "DAY:", record["cycle_day"])
    print("SHARES:", record["shares"])
    print("STATUS: BLOCKED")
    for reason in reasons:
        print("REASON:", reason)
    print("ORDERS SENT: 0")
    print("LOG:", LOG)

if __name__ == "__main__":
    main()
