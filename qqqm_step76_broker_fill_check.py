#!/usr/bin/env python3
"""STEP76: Historical broker fill reconciliation. READ ONLY."""

import json
import sqlite3
import subprocess
from decimal import Decimal
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
SEED_ID = "000042873"
SEED_DATE = "20261105"
SEED_PRICE = Decimal("276.7300")


def broker_query(command):
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip()
        )

    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise RuntimeError("Invalid broker response")
    if str(data.get("return_code")) != "0":
        raise RuntimeError(str(data.get("return_msg", data)))

    rows = data.get("결과리스트")
    if not isinstance(rows, list):
        raise RuntimeError("Missing broker result list")

    return rows


def main():
    print("STEP76 | BROKER FILL CHECK | READ ONLY")

    if not DB.is_file():
        raise RuntimeError("Ledger not found")

    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row

    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))

        if (
            meta.get("symbol") != "QQQM"
            or meta.get("execution") != "BLOCKED"
            or meta.get("shares") != "1"
            or Decimal(meta.get("total_cost", "0")) != SEED_PRICE
        ):
            raise RuntimeError("Ledger state mismatch")

        registered = con.execute(
            "SELECT * FROM historical_seed_orders "
            "WHERE broker_order_id=?",
            (SEED_ID,)
        ).fetchone()

        if registered is None:
            raise RuntimeError("Seed order not registered")

        if (
            registered["symbol"] != "QQQM"
            or registered["trade_date"] != SEED_DATE
            or registered["side"] != "BUY"
            or int(registered["qty"]) != 1
            or Decimal(registered["price"]) != SEED_PRICE
        ):
            raise RuntimeError("Seed registry mismatch")

        if con.execute(
            "SELECT COUNT(*) FROM live_order_intents"
        ).fetchone()[0]:
            raise RuntimeError("Unreviewed local order intents")

        if con.execute(
            "SELECT COUNT(*) FROM broker_fill_events"
        ).fetchone()[0]:
            raise RuntimeError("Unreviewed broker fill events")

    finally:
        con.close()

    common = [
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--profile", "quant_bin",
        "--format", "json",
        "--named",
    ]

    daily = broker_query([
        "kiwoomcli", "overseas", "accounts",
        "order-fills-daily",
        "--date", SEED_DATE,
        "--order", "filled-desc",
        "--side", "all",
        "--pages", "2",
        *common,
    ])

    period = broker_query([
        "kiwoomcli", "overseas", "accounts",
        "orders-by-period",
        "--from", SEED_DATE,
        "--to", "20261106",
        "--side", "all",
        "--pages", "2",
        *common,
    ])

    def verify(rows, source):
        if len(rows) != 1:
            raise RuntimeError(
                f"{source}: expected 1 historical order, got {len(rows)}"
            )

        r = rows[0]
        if (
            str(r.get("주문번호")) != SEED_ID
            or str(r.get("종목코드")) != "QQQM"
            or str(r.get("매도매수구분명")) != "매수"
            or int(r.get("체결수량", "-1")) != 1
            or int(r.get("주문잔량", "-1")) != 0
            or Decimal(str(r.get("체결단가"))) != SEED_PRICE
        ):
            raise RuntimeError(f"{source}: order mismatch")

        if "주문일" in r and str(r["주문일"]) != SEED_DATE:
            raise RuntimeError(f"{source}: date mismatch")

        return True

    verify(daily, "DAILY")
    verify(period, "PERIOD")

    print("BROKER ORDER:", SEED_ID)
    print("DAILY FILL: MATCH")
    print("PERIOD ORDER: MATCH")
    print("SEED: BUY 1 @ 276.73")
    print("DUPLICATE SEED APPLICATION: BLOCKED")
    print("HISTORICAL RECONCILIATION: PASS")
    print("LIVE FILL SYNC: NOT YET IMPLEMENTED")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP76 BLOCKED:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        raise SystemExit(1)
