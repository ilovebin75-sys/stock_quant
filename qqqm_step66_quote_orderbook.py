#!/usr/bin/env python3
import json
import subprocess
from decimal import Decimal, ROUND_UP

PROFILE = "quant_bin"
SYMBOL = "QQQM"
EXCHANGE = "NASDAQ"

def kiwoom_read(args):
    cmd = ["kiwoomcli", "overseas"] + args + [
        "--profile", PROFILE,
        "--format", "json"
    ]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=30
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr or result.stdout)

    data = json.loads(result.stdout)

    if not isinstance(data, dict):
        raise RuntimeError("Unexpected API response")

    if str(data.get("return_code")) != "0":
        raise RuntimeError(str(data.get("return_msg", data)))

    return data

def main():
    print("STEP66 | QQQM QUOTE + ORDERBOOK | READ ONLY")

    quote = kiwoom_read([
        "quotes", "info",
        "--exchange", EXCHANGE,
        "--code", SYMBOL
    ])

    book = kiwoom_read([
        "orderbooks", "list",
        "--exchange", EXCHANGE,
        "--code", SYMBOL
    ])

    raw = Decimal(str(quote["cur_prc"]))
    price = abs(raw)

    if not price.is_finite() or price <= 0:
        raise RuntimeError("Invalid current price")

    loc = (price * Decimal("1.10")).quantize(
        Decimal("0.01"),
        rounding=ROUND_UP
    )

    print("SYMBOL:", SYMBOL)
    print("CURRENT PRICE:", price)
    print("A-BUY LOC +10%:", loc)
    print("QUOTE DATE:", quote.get("dt", "NOT PROVIDED"))
    print("QUOTE TIME:", quote.get("bid_tm", "NOT PROVIDED"))
    print("ORDERBOOK RESPONSE:")

    print(json.dumps(
        book,
        ensure_ascii=False,
        indent=2
    ))

    print("LIVE QUOTE FRESHNESS: NOT VERIFIED")
    print("ORDER: BLOCKED")
    print("ZERO ORDERS | ZERO LEDGER WRITES")

if __name__ == "__main__":
    main()
