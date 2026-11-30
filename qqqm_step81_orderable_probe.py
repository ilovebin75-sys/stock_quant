#!/usr/bin/env python3
"""STEP81: Read-only settlement and orderable quantity probe."""

import json
import subprocess
import sqlite3
from decimal import Decimal
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
REFERENCE_LIMIT = "297.25"

def run_cli(args):
    cmd = ["kiwoomcli", "overseas"] + args + [
        "--profile", "quant_bin",
        "--format", "json", "--named"
    ]
    p = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=60, check=False
    )
    if p.returncode != 0:
        raise RuntimeError(
            "API query failed: " +
            (p.stderr or p.stdout)[-500:]
        )
    data = json.loads(p.stdout)
    if not isinstance(data, dict):
        raise RuntimeError("Unexpected API response")
    if str(data.get("return_code")) != "0":
        raise RuntimeError("Broker return_code not zero")
    return data

def main():
    print("STEP81 | SETTLEMENT & ORDERABLE QTY | READ ONLY")

    with sqlite3.connect(
        f"file:{DB}?mode=ro", uri=True
    ) as con:
        meta = dict(con.execute("SELECT key,value FROM meta"))

    if meta.get("symbol") != "QQQM":
        raise RuntimeError("Unexpected strategy symbol")
    if meta.get("execution") != "BLOCKED":
        raise RuntimeError("Ledger is not BLOCKED")

    balance = run_cli(["accounts", "balance"])
    cash = run_cli(["accounts", "cash"])

    qqqm = [
        x for x in balance.get("결과리스트", [])
        if x.get("종목코드") == "QQQM"
    ]
    usd = [
        x for x in cash.get("결과리스트", [])
        if x.get("통화코드") == "USD"
    ]

    if len(qqqm) != 1 or len(usd) != 1:
        raise RuntimeError("QQQM or USD record mismatch")

    holding = qqqm[0]
    funds = usd[0]

    shares = int(holding["보유수량"])
    settled = int(holding["결제기준수량"])
    sellable = int(holding["매도가능수량"])
    cost = Decimal(holding["매입단가"])
    usd_cash = Decimal(funds["외화예수금"])
    usd_orderable = Decimal(funds["외화주문가능금액"])

    if shares != int(meta["shares"]):
        raise RuntimeError("Share count mismatch")
    if cost * shares != Decimal(meta["total_cost"]):
        raise RuntimeError("Cost basis mismatch")

    print("QQQM SHARES:", shares)
    print("SETTLED SHARES:", settled)
    print("SELLABLE SHARES:", sellable)
    print("USD CASH:", usd_cash)
    print("USD ORDERABLE:", usd_orderable)

    if settled != shares:
        print("SETTLEMENT: NOT FULLY REFLECTED")
    else:
        print("SETTLEMENT: QUANTITY MATCH")

    print("REFERENCE LIMIT:", REFERENCE_LIMIT)
    print("ORDERABLE QUANTITY API: QUERYING")

    result = run_cli([
        "orders", "orderable-quantity",
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--price", REFERENCE_LIMIT,
    ])

    print("ORDERABLE API RESPONSE:")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    print("ORDERABLE QTY: NOT YET INDEPENDENTLY PARSED")
    print("REFERENCE LIMIT: NOT A LIVE QUOTE")
    print("RESULT: DIAGNOSTIC COMPLETE")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP81 BLOCKED:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        raise SystemExit(1)
