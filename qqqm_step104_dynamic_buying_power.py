#!/usr/bin/env python3
"""STEP104: QQQM dynamic buying-power check. READ ONLY."""

import argparse
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path

from qqqm_step82_buying_power_gate import (
    api_call,
    amount,
    quantity,
    unique_record,
)

DB = Path("qqqm_state/cycle_ledger.sqlite3")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--price", required=True)
    parser.add_argument("--qty", type=int, default=1)
    args = parser.parse_args()

    try:
        price = Decimal(args.price)
    except InvalidOperation:
        raise SystemExit("BLOCKED: invalid price")

    if not price.is_finite() or price <= 0:
        raise SystemExit("BLOCKED: invalid price")

    if args.qty < 1 or args.qty > 2:
        raise SystemExit("BLOCKED: quantity must be 1 or 2")

    with sqlite3.connect(
        f"file:{DB.resolve()}?mode=ro", uri=True
    ) as con:
        meta = dict(con.execute("SELECT key,value FROM meta"))

    if meta.get("symbol") != "QQQM":
        raise SystemExit("BLOCKED: invalid symbol")

    if meta.get("profile") != "quant_bin":
        raise SystemExit("BLOCKED: invalid profile")

    if meta.get("execution") != "BLOCKED":
        raise SystemExit("BLOCKED: unexpected execution")

    balance = api_call(["accounts", "balance"])
    cash = api_call(["accounts", "cash"])

    orderable = api_call([
        "orders", "orderable-quantity",
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--price", str(price)
    ])

    holding = unique_record(balance, "종목코드", "QQQM")
    usd = unique_record(cash, "통화코드", "USD")

    shares = quantity(holding["보유수량"], "보유수량")
    broker_cost = amount(
        holding["매입단가"], "매입단가"
    ) * shares

    qty100 = quantity(
        orderable["증거금100%종목 주문가능수량"],
        "증거금100%종목 주문가능수량"
    )
    qty_no_margin = quantity(
        orderable["미수불가 주문가능수량"],
        "미수불가 주문가능수량"
    )
    power = amount(
        orderable["증거금100%종목 주문가능금액"],
        "증거금100%종목 주문가능금액"
    )
    usd_cash = amount(usd["외화예수금"], "외화예수금")
    order_cash = amount(
        orderable["주문가능현금"], "주문가능현금"
    )

    reasons = []

    if shares != int(meta["shares"]):
        reasons.append("BROKER_LEDGER_SHARE_MISMATCH")

    if broker_cost != Decimal(meta["total_cost"]):
        reasons.append("BROKER_LEDGER_COST_MISMATCH")

    if orderable.get("통화") != "USD":
        reasons.append("INVALID_CURRENCY")

    if str(orderable.get("적용증거금율")) != "100%":
        reasons.append("INVALID_MARGIN_RATE")

    if orderable.get("원화주문신청여부") != "N":
        reasons.append("KRW_ORDER_REQUIRES_REVIEW")

    required = price * args.qty

    if qty100 < args.qty:
        reasons.append("INSUFFICIENT_100_PERCENT_QUANTITY")

    if qty_no_margin < args.qty:
        reasons.append("INSUFFICIENT_NO_MARGIN_QUANTITY")

    if power < required:
        reasons.append("INSUFFICIENT_BUYING_POWER")

    if usd_cash < required:
        reasons.append("INSUFFICIENT_USD_CASH")

    if order_cash < required:
        reasons.append("INSUFFICIENT_ORDERABLE_CASH")

    print("STEP104 | DYNAMIC BUYING POWER")
    print("SYMBOL: QQQM")
    print("PRICE:", price)
    print("QTY:", args.qty)
    print("REQUIRED USD:", required)
    print("BROKER SHARES:", shares)
    print("LEDGER SHARES:", meta["shares"])
    print("100% ORDERABLE QTY:", qty100)
    print("NO-MARGIN ORDERABLE QTY:", qty_no_margin)
    print("100% BUYING POWER:", power)
    print("USD CASH:", usd_cash)
    print("ORDERABLE CASH:", order_cash)

    if reasons:
        print("BUYING POWER: BLOCKED")
        for reason in reasons:
            print("REASON:", reason)
    else:
        print("BUYING POWER: CHECKS PASSED")
        print("NOTE: NOT A LIVE ORDER APPROVAL")

    print("LIVE ORDER: BLOCKED")
    print("ORDERS SENT: 0")


if __name__ == "__main__":
    main()
