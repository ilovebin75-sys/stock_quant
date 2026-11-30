#!/usr/bin/env python3
"""STEP82: Read-only QQQM cash buying-power gate."""

import json
import sqlite3
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
REFERENCE_PRICE = Decimal("297.25")
PROFILE = "quant_bin"


def api_call(args):
    cmd = [
        "kiwoomcli", "overseas", *args,
        "--profile", PROFILE,
        "--format", "json", "--named"
    ]

    p = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False
    )

    if p.returncode:
        raise RuntimeError(
            "Broker query failed: " +
            (p.stderr or p.stdout)[-400:]
        )

    data = json.loads(p.stdout)

    if not isinstance(data, dict):
        raise RuntimeError("Invalid API response")

    if str(data.get("return_code")) != "0":
        raise RuntimeError("Broker API rejected query")

    return data


def amount(value, field):
    try:
        x = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise RuntimeError(f"Invalid numeric field: {field}")

    if not x.is_finite() or x < 0:
        raise RuntimeError(f"Invalid amount: {field}")

    return x


def quantity(value, field):
    raw = str(value).strip()

    if not raw.isdigit():
        raise RuntimeError(f"Invalid quantity: {field}")

    return int(raw)


def unique_record(data, field, value):
    rows = data.get("결과리스트")

    if not isinstance(rows, list):
        raise RuntimeError("Missing result list")

    matched = [
        r for r in rows
        if isinstance(r, dict) and r.get(field) == value
    ]

    if len(matched) != 1:
        raise RuntimeError(f"Record mismatch: {value}")

    return matched[0]


def main():
    print("STEP82 | QQQM BUYING POWER GATE | READ ONLY")

    if not DB.is_file():
        raise RuntimeError("Ledger missing")

    con = sqlite3.connect(
        f"file:{DB}?mode=ro", uri=True
    )

    try:
        meta = dict(con.execute(
            "SELECT key, value FROM meta"
        ))
    finally:
        con.close()

    if meta.get("symbol") != "QQQM":
        raise RuntimeError("Unexpected strategy symbol")

    if meta.get("execution") != "BLOCKED":
        raise RuntimeError("Trading block not confirmed")

    balance = api_call(["accounts", "balance"])
    cash = api_call(["accounts", "cash"])

    orderable = api_call([
        "orders", "orderable-quantity",
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--price", str(REFERENCE_PRICE)
    ])

    holding = unique_record(
        balance, "종목코드", "QQQM"
    )
    usd = unique_record(
        cash, "통화코드", "USD"
    )

    shares = quantity(
        holding["보유수량"], "보유수량"
    )
    settled = quantity(
        holding["결제기준수량"], "결제기준수량"
    )
    broker_cost = amount(
        holding["매입단가"], "매입단가"
    ) * shares

    if shares != int(meta["shares"]):
        raise RuntimeError("Share mismatch")

    if broker_cost != Decimal(meta["total_cost"]):
        raise RuntimeError("Cost mismatch")

    if orderable.get("통화") != "USD":
        raise RuntimeError("Unexpected currency")

    if str(orderable.get("적용증거금율")) != "100%":
        raise RuntimeError("Unexpected margin rate")

    if orderable.get("원화주문신청여부") != "N":
        raise RuntimeError("KRW order configuration requires review")

    qty_100 = quantity(
        orderable["증거금100%종목 주문가능수량"],
        "100% orderable quantity"
    )

    qty_no_margin = quantity(
        orderable["미수불가 주문가능수량"],
        "No-margin orderable quantity"
    )

    power_100 = amount(
        orderable["증거금100%종목 주문가능금액"],
        "100% buying power"
    )

    cash_available = amount(
        usd["외화예수금"],
        "USD cash"
    )

    order_cash = amount(
        orderable["주문가능현금"],
        "Orderable cash"
    )

    print("QQQM SHARES:", shares)
    print("SETTLED SHARES:", settled)
    print("MARGIN RATE: 100%")
    print("100% ORDERABLE QTY:", qty_100)
    print("NO-MARGIN ORDERABLE QTY:", qty_no_margin)
    print("USD CASH:", cash_available)
    print("ORDERABLE CASH:", order_cash)
    print("100% BUYING POWER:", power_100)
    print("REFERENCE PRICE:", REFERENCE_PRICE)

    reasons = []

    if settled != shares:
        reasons.append("SETTLEMENT NOT FULLY REFLECTED")

    if qty_100 < 1:
        reasons.append("100% ORDERABLE QTY BELOW 1")

    if qty_no_margin < 1:
        reasons.append("NO-MARGIN QTY BELOW 1")

    if power_100 < REFERENCE_PRICE:
        reasons.append("INSUFFICIENT BUYING POWER")

    if cash_available < REFERENCE_PRICE:
        reasons.append("INSUFFICIENT USD CASH")

    if order_cash < REFERENCE_PRICE:
        reasons.append("INSUFFICIENT ORDERABLE CASH")

    if reasons:
        print("BUYING POWER GATE: BLOCKED")
        for reason in reasons:
            print("REASON:", reason)
    else:
        print("BUYING POWER GATE: CHECKS PASSED")
        print("NOTE: NOT A LIVE TRADING APPROVAL")

    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            "STEP82 BLOCKED:",
            type(exc).__name__,
            str(exc)
        )
        print("ORDER: BLOCKED")
        raise SystemExit(1)
