#!/usr/bin/env python3
"""STEP79: Read-only broker/ledger reconciliation gate."""

import json
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

DB = Path("qqqm_state/cycle_ledger.sqlite3")
CONTROL = Path("qqqm_state/qqqm_control.json")
SCANNER = Path("qqqm_step77_new_order_scan.py")


def check_local_state():
    if not DB.is_file():
        raise RuntimeError("Ledger database missing")

    if not CONTROL.is_file():
        raise RuntimeError("STOP control file missing")

    control = json.loads(CONTROL.read_text())

    # STEP62 control format may contain nested or direct fields.
    # Never infer that trading is enabled from a missing field.
    if "STOPPED" not in json.dumps(control).upper():
        raise RuntimeError("STOPPED state not confirmed")

    con = sqlite3.connect(
        f"file:{DB}?mode=ro", uri=True
    )

    try:
        meta = dict(con.execute(
            "SELECT key, value FROM meta"
        ))

        expected = {
            "symbol": "QQQM",
            "execution": "BLOCKED",
            "cycle_number": "1",
            "cycle_day": "0",
            "shares": "1",
            "pending_reconciliation": "NO",
            "pending_rollover": "NO",
        }

        for key, value in expected.items():
            if meta.get(key) != value:
                raise RuntimeError(
                    f"Unexpected ledger value: {key}"
                )

        if Decimal(meta.get("total_cost", "0")) != Decimal("276.7300"):
            raise RuntimeError("Cost basis mismatch")

        fills = con.execute(
            "SELECT fill_id, day, side, bucket, qty, "
            "price, cycle_number FROM fills"
        ).fetchall()

        if len(fills) != 1:
            raise RuntimeError("Unexpected fill count")

        fill = fills[0]

        if (
            fill[0] != "SEED_20261105_QQQM_1_2767300"
            or fill[1] != "2026-11-05"
            or fill[2] != "BUY"
            or fill[3] != "SEED"
            or fill[4] != 1
            or Decimal(str(fill[5])) != Decimal("276.7300")
            or fill[6] != 0
        ):
            raise RuntimeError("Seed fill mismatch")

        seeds = con.execute(
            "SELECT broker_order_id, trade_date, symbol, "
            "side, qty, price FROM historical_seed_orders"
        ).fetchall()

        if len(seeds) != 1:
            raise RuntimeError("Historical seed count mismatch")

        seed = seeds[0]

        if (
            seed[0] != "000042873"
            or seed[1] != "20261105"
            or seed[2] != "QQQM"
            or seed[3] != "BUY"
            or seed[4] != 1
            or Decimal(str(seed[5])) != Decimal("276.7300")
        ):
            raise RuntimeError("Historical seed mismatch")

        for table in ("live_order_intents", "broker_fill_events"):
            count = con.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]

            if count != 0:
                raise RuntimeError(
                    f"{table}: unreviewed records={count}"
                )

        print("LOCAL LEDGER: MATCH")
        print("HISTORICAL SEED: VERIFIED")
        print("LOCAL INTENTS: 0")
        print("BROKER FILL EVENTS: 0")
        print("CONTROL: STOPPED")

    finally:
        con.close()


def check_broker():
    if not SCANNER.is_file():
        raise RuntimeError("STEP77 scanner missing")

    result = subprocess.run(
        [sys.executable, str(SCANNER)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    if result.returncode:
        raise RuntimeError(
            "STEP77 failed: " +
            (result.stdout + result.stderr)[-1500:]
        )

    output = result.stdout

    required = [
        "REGISTERED HISTORICAL SEED: 1",
        "UNRECOGNIZED ORDERS: 0",
        "RESULT: ONLY REGISTERED SEED FOUND",
        "LIVE FILL SYNC: DISABLED",
        "ZERO ORDER CALLS | ZERO LEDGER WRITES",
    ]

    for marker in required:
        if marker not in output:
            raise RuntimeError(
                f"STEP77 expected result missing: {marker}"
            )

    print("BROKER HISTORY SCAN: PASS")
    print("UNRECOGNIZED ORDERS: 0")
    print("NOTE: BROKER HISTORY COMPLETENESS UNVERIFIED")


def main():
    print("STEP79 | BROKER-LEDGER GATE | READ ONLY")

    check_local_state()
    check_broker()

    # Verify local state has not changed during broker query.
    check_local_state()

    print("RESULT: READ-ONLY RECONCILIATION PASSED")
    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDER: BLOCKED")
    print("ZERO ORDER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            "STEP79 BLOCKED:",
            type(exc).__name__,
            str(exc)
        )
        print("ORDER: BLOCKED")
        raise SystemExit(1)
