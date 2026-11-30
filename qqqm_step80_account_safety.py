#!/usr/bin/env python3
"""STEP80: Read-only Kiwoom account safety inspection."""

import json
import sqlite3
import subprocess
from decimal import Decimal
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
PROFILE = "quant_bin"

def call_account(command):
    cmd = [
        "kiwoomcli", "overseas", "accounts", command,
        "--profile", PROFILE,
        "--format", "json", "--named"
    ]
    p = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=45, check=False
    )
    combined = p.stdout + "\n" + p.stderr

    if command == "open-orders" and "571758" in combined:
        return {"no_orders_reported": True}

    if p.returncode != 0:
        raise RuntimeError(f"{command}: API query failed")

    data = json.loads(p.stdout)
    if not isinstance(data, dict):
        raise RuntimeError(f"{command}: invalid response")
    if str(data.get("return_code")) != "0":
        raise RuntimeError(f"{command}: broker error")

    return data

def main():
    print("STEP80 | ACCOUNT SAFETY | READ ONLY")

    if not DB.is_file():
        raise RuntimeError("Ledger missing")

    with sqlite3.connect(
        f"file:{DB}?mode=ro", uri=True
    ) as db:
        meta = dict(db.execute(
            "SELECT key, value FROM meta"
        ))

    if meta.get("symbol") != "QQQM":
        raise RuntimeError("Unexpected strategy symbol")
    if meta.get("execution") != "BLOCKED":
        raise RuntimeError("Trading block not confirmed")

    balance = call_account("balance")
    cash = call_account("cash")
    orders = call_account("open-orders")

    holdings = [
        r for r in balance.get("결과리스트", [])
        if r.get("종목코드") == "QQQM"
    ]

    if len(holdings) != 1:
        raise RuntimeError("QQQM holding missing or duplicated")

    holding = holdings[0]
    shares = int(holding["보유수량"])
    settled = int(holding["결제기준수량"])
    sellable = int(holding["매도가능수량"])
    account_price = Decimal(holding["매입단가"])

    ledger_shares = int(meta["shares"])
    ledger_cost = Decimal(meta["total_cost"])

    if shares != ledger_shares:
        raise RuntimeError("Broker/ledger share mismatch")
    if account_price * shares != ledger_cost:
        raise RuntimeError("Broker/ledger cost mismatch")

    usd = [
        r for r in cash.get("결과리스트", [])
        if r.get("통화코드") == "USD"
    ]
    if len(usd) != 1:
        raise RuntimeError("USD cash record missing")

    usd_cash = Decimal(usd[0]["외화예수금"])
    orderable = Decimal(usd[0]["외화주문가능금액"])

    print("QQQM BROKER SHARES:", shares)
    print("QQQM LEDGER SHARES:", ledger_shares)
    print("QQQM COST BASIS:", ledger_cost)
    print("SETTLED SHARES:", settled)
    print("SELLABLE SHARES:", sellable)
    print("USD CASH:", usd_cash)
    print("USD ORDERABLE:", orderable)

    if orders.get("no_orders_reported"):
        print("OPEN ORDERS: NONE REPORTED (571758)")
        print("OPEN ORDER COMPLETENESS: UNVERIFIED")
    else:
        rows = orders.get("결과리스트")
        if not isinstance(rows, list):
            raise RuntimeError("Open order list missing")
        print("OPEN ORDER ROWS:", len(rows))
        if rows:
            raise RuntimeError("Open orders require review")

    if settled != shares:
        print("SETTLEMENT: PENDING / REQUIRES RECHECK")

    if orderable < Decimal("297.25"):
        print("BUYING POWER: INSUFFICIENT FOR REFERENCE LOC")
    else:
        print("BUYING POWER: REQUIRES ORDERABLE-QTY CHECK")

    print("RESULT: HOLDINGS MATCH | LIVE TRADE BLOCKED")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP80 BLOCKED:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        raise SystemExit(1)
