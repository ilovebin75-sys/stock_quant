#!/usr/bin/env python3
"""STEP107: QQQM broker/ledger reconciliation. READ ONLY."""

import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "qqqm_state/cycle_ledger.sqlite3"
CONTROL = BASE / "qqqm_state/qqqm_control.json"
LOG = BASE / "qqqm_state/step107_reconciliation.jsonl"

SEED_DATE = "20261105"
SEED_ORDER = "000042873"
SEED_PRICE = Decimal("276.73")
SEED_QTY = 1

def broker_fills():
    cmd = [
        "kiwoomcli", "overseas",
        "accounts", "order-fills-daily",
        "--date", SEED_DATE,
        "--order", "filled-desc",
        "--side", "all",
        "--exchange", "NASDAQ",
        "--code", "QQQM",
        "--pages", "2",
        "--profile", "quant_bin",
        "--format", "json",
    ]

    p = subprocess.run(
        cmd,
        cwd=BASE,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    if p.returncode != 0:
        raise RuntimeError("Broker fills query failed")

    data = json.loads(p.stdout)

    if str(data.get("return_code")) != "0":
        raise RuntimeError("Broker rejected fills query")

    rows = data.get("result_list")

    if not isinstance(rows, list):
        raise RuntimeError("Missing broker fills list")

    return rows


def main():
    reasons = []

    with sqlite3.connect(
        f"file:{DB.resolve()}?mode=ro",
        uri=True
    ) as con:
        meta = dict(con.execute(
            "SELECT key,value FROM meta"
        ))

        intents = con.execute("""
            SELECT intent_id, status, broker_order_ref
            FROM live_order_intents
        """).fetchall()

        local_fills = con.execute("""
            SELECT fill_id, day, side, bucket, qty, price
            FROM fills
        """).fetchall()

        broker_events = con.execute("""
            SELECT event_id, intent_id, trade_date,
                   side, qty, price
            FROM broker_fill_events
        """).fetchall()

    control = json.loads(
        CONTROL.read_text(encoding="utf-8")
    )

    if meta.get("symbol") != "QQQM":
        reasons.append("SYMBOL_MISMATCH")

    if meta.get("profile") != "quant_bin":
        reasons.append("PROFILE_MISMATCH")

    if meta.get("execution") != "BLOCKED":
        reasons.append("UNEXPECTED_EXECUTION_STATE")

    if control.get("mode") != "STOPPED":
        reasons.append("CONTROL_NOT_STOPPED")

    if meta.get("pending_reconciliation") != "NO":
        reasons.append("PENDING_RECONCILIATION")

    if intents:
        reasons.append("ORDER_INTENTS_REQUIRE_REVIEW")

    if broker_events:
        reasons.append("BROKER_EVENTS_REQUIRE_REVIEW")

    if len(local_fills) != 1:
        reasons.append("UNEXPECTED_LOCAL_FILL_COUNT")

    try:
        shares = int(meta["shares"])
        total_cost = Decimal(meta["total_cost"])

        if shares != SEED_QTY:
            reasons.append("LEDGER_SHARES_MISMATCH")

        if total_cost != SEED_PRICE * SEED_QTY:
            reasons.append("LEDGER_COST_MISMATCH")

    except (KeyError, ValueError, ArithmeticError):
        reasons.append("INVALID_LEDGER_VALUES")

    rows = broker_fills()

    matches = [
        row for row in rows
        if row.get("ord_no") == SEED_ORDER
        and row.get("stk_cd") == "QQQM"
    ]

    if len(matches) != 1:
        reasons.append("SEED_ORDER_NOT_UNIQUE")
    else:
        row = matches[0]

        if row.get("slby_tp_nm") != "매수":
            reasons.append("SEED_SIDE_MISMATCH")

        if row.get("ord_stat_nm") != "체결완료":
            reasons.append("SEED_NOT_FULLY_FILLED")

        if int(row.get("cntr_qty", "-1")) != SEED_QTY:
            reasons.append("SEED_QUANTITY_MISMATCH")

        if Decimal(row.get("cntr_uv", "-1")) != SEED_PRICE:
            reasons.append("SEED_PRICE_MISMATCH")

        if int(row.get("ord_remnq", "-1")) != 0:
            reasons.append("SEED_REMAINING_QUANTITY")

    if len(local_fills) == 1:
        _, _, side, _, qty, price = local_fills[0]

        if side != "BUY":
            reasons.append("LOCAL_SEED_SIDE_MISMATCH")

        if int(qty) != SEED_QTY:
            reasons.append("LOCAL_SEED_QTY_MISMATCH")

        if Decimal(price) != SEED_PRICE:
            reasons.append("LOCAL_SEED_PRICE_MISMATCH")

    record = {
        "checked_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "symbol": "QQQM",
        "seed_order": SEED_ORDER,
        "seed_qty": SEED_QTY,
        "seed_price": str(SEED_PRICE),
        "local_intents": len(intents),
        "local_broker_events": len(broker_events),
        "local_fills": len(local_fills),
        "seed_check": (
            "PASS" if not reasons else "BLOCKED"
        ),
        "reasons": reasons,
        "live_orders_enabled": False,
        "orders_sent": 0,
    }

    LOG.parent.mkdir(parents=True, exist_ok=True)

    with LOG.open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(record, ensure_ascii=False)
            + "\n"
        )

    print("STEP107 | SEED RECONCILIATION")
    print("SYMBOL: QQQM")
    print("SEED ORDER:", SEED_ORDER)
    print("SEED SHARES:", SEED_QTY)
    print("SEED PRICE:", SEED_PRICE)
    print("LOCAL FILLS:", len(local_fills))
    print("ORDER INTENTS:", len(intents))
    print("BROKER EVENTS:", len(broker_events))
    print("SEED CHECK:", record["seed_check"])

    for reason in reasons:
        print("REASON:", reason)

    print("ONGOING FILL RECONCILIATION: NOT VERIFIED")
    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDERS SENT: 0")
    print("LEDGER WRITES: 0")
    print("LOG:", LOG)

    if reasons:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if isinstance(exc, SystemExit):
            raise
        print("STEP107 BLOCKED:", type(exc).__name__, str(exc))
        print("ORDERS SENT: 0")
        raise SystemExit(1)
