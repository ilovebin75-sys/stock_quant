#!/usr/bin/env python3
"""STEP67: QQQM quote safety checks. READ ONLY."""

import json
import subprocess
from datetime import datetime
from decimal import Decimal, ROUND_UP
from zoneinfo import ZoneInfo

SYMBOL = "QQQM"
PROFILE = "quant_bin"
EXCHANGE = "NASDAQ"


def read_api(section, action):
    cmd = [
        "kiwoomcli", "overseas", section, action,
        "--exchange", EXCHANGE,
        "--code", SYMBOL,
        "--profile", PROFILE,
        "--format", "json"
    ]

    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=30
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip()
        )

    data = json.loads(result.stdout)

    if not isinstance(data, dict):
        raise RuntimeError("Unexpected API response")

    if str(data.get("return_code")) != "0":
        raise RuntimeError(str(data.get("return_msg", data)))

    if data.get("stk_cd") != SYMBOL:
        raise RuntimeError("Symbol mismatch")

    if data.get("stex_tp") != "ND":
        raise RuntimeError("Exchange mismatch")

    return data


def price_value(data, field):
    raw = str(data.get(field, "")).strip()

    if not raw:
        raise ValueError(f"Missing field: {field}")

    value = abs(Decimal(raw))

    if not value.is_finite() or value <= 0:
        raise ValueError(f"Invalid price: {field}")

    return value


def main():
    print("STEP67 | QQQM QUOTE SAFETY | READ ONLY")

    quote = read_api("quotes", "info")
    book = read_api("orderbooks", "list")

    now_ny = datetime.now(ZoneInfo("America/New_York"))
    failures = []

    current = price_value(quote, "cur_prc")
    book_current = price_value(book, "cur_prc")
    ask = price_value(book, "sel_1bid")
    bid = price_value(book, "buy_1bid")

    if current != book_current:
        failures.append("QUOTE / ORDERBOOK PRICE MISMATCH")

    if ask < bid:
        failures.append("CROSSED ORDERBOOK")

    spread = ask - bid
    spread_pct = spread / current * Decimal("100")

    if spread_pct > Decimal("1"):
        failures.append("SPREAD ABOVE 1%")

    raw_date = str(book.get("dt", ""))
    raw_time = str(book.get("bid_tm", ""))

    try:
        book_date = datetime.strptime(
            raw_date, "%Y%m%d"
        ).date()

        if book_date != now_ny.date():
            failures.append("QUOTE DATE NOT CURRENT NY DATE")
    except ValueError:
        failures.append("INVALID ORDERBOOK DATE")

    loc = (
        current * Decimal("1.10")
    ).quantize(Decimal("0.01"), rounding=ROUND_UP)

    # The broker's bid_tm timezone and quote delay
    # have not yet been independently established.
    failures.append("QUOTE TIMEZONE / DELAY UNVERIFIED")

    print("CURRENT NY:", now_ny.isoformat())
    print("QUOTE CURRENT:", current)
    print("ORDERBOOK CURRENT:", book_current)
    print("BEST ASK:", ask)
    print("BEST BID:", bid)
    print("SPREAD USD:", spread)
    print("SPREAD PCT:", f"{spread_pct:.4f}%")
    print("ORDERBOOK DATE:", raw_date)
    print("ORDERBOOK TIME:", raw_time)
    print("A-BUY LOC +10%:", loc)

    print("SAFETY CHECK:")
    for reason in failures:
        print("BLOCK:", reason)

    print("ORDER: BLOCKED")
    print("ZERO ORDERS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP67 ERROR:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        print("ZERO ORDERS | ZERO LEDGER WRITES")
        raise SystemExit(1)
