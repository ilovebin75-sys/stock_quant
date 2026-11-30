#!/usr/bin/env python3
"""STEP77: Read-only QQQM order discovery and classification."""

import json
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path("qqqm_state/cycle_ledger.sqlite3")
START_DATE = "20261105"
PROFILE = "quant_bin"


def query_broker(end_date):
    cmd = [
        "kiwoomcli", "overseas", "accounts",
        "orders-by-period",
        "--from", START_DATE,
        "--to", end_date,
        "--side", "all",
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--pages", "0",
        "--profile", PROFILE,
        "--format", "json",
        "--named",
    ]

    result = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=90, check=False
    )

    if result.returncode:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip()
        )

    data = json.loads(result.stdout)

    if not isinstance(data, dict):
        raise RuntimeError("Unexpected API response")

    if str(data.get("return_code")) != "0":
        raise RuntimeError(str(data.get("return_msg", data)))

    rows = data.get("결과리스트")

    if not isinstance(rows, list):
        raise RuntimeError("Missing result list")

    return rows


def main():
    print("STEP77 | QQQM NEW ORDER SCAN | READ ONLY")

    if not DB.is_file():
        raise RuntimeError("Ledger database missing")

    con = sqlite3.connect(
        f"file:{DB}?mode=ro", uri=True
    )
    con.row_factory = sqlite3.Row

    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))

        if (
            meta.get("symbol") != "QQQM"
            or meta.get("execution") != "BLOCKED"
        ):
            raise RuntimeError("Unexpected ledger state")

        seed_rows = con.execute(
            "SELECT broker_order_id, trade_date, symbol, "
            "side, qty, price FROM historical_seed_orders"
        ).fetchall()

        if len(seed_rows) != 1:
            raise RuntimeError("Expected exactly one registered seed")

        seed = seed_rows[0]

        if (
            seed["broker_order_id"] != "000042873"
            or seed["trade_date"] != START_DATE
            or seed["symbol"] != "QQQM"
            or seed["side"] != "BUY"
            or int(seed["qty"]) != 1
            or str(seed["price"]) not in ("276.7300", "276.73")
        ):
            raise RuntimeError("Historical seed registry mismatch")

        intents = con.execute(
            "SELECT intent_id, broker_order_ref, status "
            "FROM live_order_intents"
        ).fetchall()

        if intents:
            raise RuntimeError(
                "Local intents exist; manual reconciliation required"
            )

        if con.execute(
            "SELECT COUNT(*) FROM broker_fill_events"
        ).fetchone()[0]:
            raise RuntimeError(
                "Existing broker fill events need review"
            )

    finally:
        con.close()

    end_date = datetime.now(
        ZoneInfo("America/New_York")
    ).strftime("%Y%m%d")

    if end_date < START_DATE:
        raise RuntimeError("Invalid date range")

    print("SCAN RANGE:", START_DATE, "-", end_date)

    rows = query_broker(end_date)

    seen = set()
    historical = 0
    unknown = []

    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError("Malformed order row")

        order_id = str(row.get("주문번호", "")).strip()
        order_date = str(row.get("주문일", "")).strip()
        symbol = str(row.get("종목코드", "")).strip()

        if not order_id or len(order_date) != 8:
            raise RuntimeError("Missing order identity")

        if symbol != "QQQM":
            raise RuntimeError("Unexpected symbol in broker result")

        key = (order_date, order_id)

        if key in seen:
            raise RuntimeError("Repeated order identity in response")

        seen.add(key)

        if key == (START_DATE, "000042873"):
            if (
                str(row.get("매도매수구분명")) != "매수"
                or int(row.get("주문수량", "-1")) != 1
                or int(row.get("체결수량", "-1")) != 1
                or int(row.get("주문잔량", "-1")) != 0
                or str(row.get("체결단가", "")).strip()
                   not in ("276.7300", "276.73")
            ):
                raise RuntimeError("Historical seed changed")

            historical += 1
        else:
            unknown.append(row)

    if historical != 1:
        raise RuntimeError(
            "Historical seed missing or incomplete scan"
        )

    print("BROKER ORDER ROWS:", len(rows))
    print("REGISTERED HISTORICAL SEED:", historical)
    print("UNRECOGNIZED ORDERS:", len(unknown))

    for row in unknown:
        print(
            "REVIEW REQUIRED:",
            "date=", row.get("주문일"),
            "order=", row.get("주문번호"),
            "side=", row.get("매도매수구분명"),
            "ordered=", row.get("주문수량"),
            "filled=", row.get("체결수량"),
            "remaining=", row.get("주문잔량"),
        )

    if unknown:
        print("RESULT: UNKNOWN ORDERS FOUND - MANUAL REVIEW")
    else:
        print("RESULT: ONLY REGISTERED SEED FOUND")

    print("NOTE: API HISTORY COMPLETENESS NOT PROVEN")
    print("LIVE FILL SYNC: DISABLED")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            "STEP77 BLOCKED:",
            type(exc).__name__,
            str(exc)
        )
        print("ORDER: BLOCKED")
        raise SystemExit(1)
