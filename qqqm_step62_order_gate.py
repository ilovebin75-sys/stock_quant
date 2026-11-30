#!/usr/bin/env python3
"""STEP62: QQQM order safety gate. No broker orders."""

import argparse
import sqlite3
from pathlib import Path

from qqqm_auto_control import locked, read_state

DB = Path("qqqm_state/cycle_ledger.sqlite3")


def inspect_gate(side, symbol, quantity):
    with locked():
        state = read_state()
        reasons = []

        if state["mode"] != "REVIEW_REQUIRED":
            reasons.append("control=" + state["mode"])

        if symbol != "QQQM":
            reasons.append("symbol not QQQM")

        if side not in ("BUY", "SELL"):
            reasons.append("invalid side")

        if quantity < 1:
            reasons.append("quantity must be positive")

        try:
            con = sqlite3.connect(
                f"file:{DB.resolve()}?mode=ro",
                uri=True
            )
            try:
                meta = dict(
                    con.execute("SELECT key,value FROM meta")
                )
            finally:
                con.close()

            if meta.get("execution") != "BLOCKED":
                reasons.append(
                    "unexpected ledger execution setting"
                )

            if meta.get("pending_reconciliation") != "NO":
                reasons.append(
                    "broker reconciliation incomplete"
                )

        except (OSError, sqlite3.Error):
            reasons.append("ledger unavailable")

        reasons.append(
            "NO LIVE ORDER TRANSPORT OR APPROVAL"
        )

        return state["mode"], reasons


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "check",
            "simulate-buy",
            "simulate-sell"
        ]
    )

    args = parser.parse_args()

    side = (
        "SELL"
        if args.action == "simulate-sell"
        else "BUY"
    )

    mode, reasons = inspect_gate(
        side, "QQQM", 1
    )

    print("STEP62 | QQQM ORDER GATE")
    print("CONTROL:", mode)
    print("ORDER: BLOCKED")

    for reason in reasons:
        print("REASON:", reason)

    print(
        "ZERO BROKER CALLS | ZERO ORDERS | "
        "ZERO LEDGER WRITES"
    )


if __name__ == "__main__":
    main()
