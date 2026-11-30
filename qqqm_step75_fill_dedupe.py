#!/usr/bin/env python3
"""STEP75: Offline cumulative-fill reconciliation tests."""

import sqlite3
from decimal import Decimal

SEED_ORDER = "000042873"
SYMBOL = "QQQM"


def money(value):
    result = Decimal(str(value))
    if not result.is_finite() or result <= 0:
        raise ValueError("Invalid fill price")
    return result


def setup(db):
    db.execute("""
        CREATE TABLE order_fill_progress (
            order_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            cumulative_qty INTEGER NOT NULL,
            cumulative_value TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE fill_deltas (
            order_id TEXT NOT NULL,
            cumulative_qty INTEGER NOT NULL,
            delta_qty INTEGER NOT NULL,
            delta_value TEXT NOT NULL,
            PRIMARY KEY (order_id, cumulative_qty)
        )
    """)


def reconcile(db, order_id, symbol, side, qty, avg_price):
    if order_id == SEED_ORDER:
        raise ValueError("Historical seed must not be re-applied")
    if symbol != SYMBOL or side not in ("BUY", "SELL"):
        raise ValueError("Unexpected symbol or side")
    if type(qty) is not int or qty <= 0:
        raise ValueError("Invalid cumulative quantity")

    price = money(avg_price)
    total = price * qty

    with db:
        old = db.execute(
            "SELECT symbol, side, cumulative_qty, cumulative_value "
            "FROM order_fill_progress WHERE order_id=?",
            (order_id,)
        ).fetchone()

        if old:
            old_symbol, old_side, old_qty, old_value_raw = old
            old_value = Decimal(old_value_raw)

            if (old_symbol, old_side) != (symbol, side):
                raise ValueError("Order identity changed")
            if qty < old_qty:
                raise ValueError("Cumulative quantity decreased")
            if qty == old_qty:
                if total != old_value:
                    raise ValueError("Same quantity, changed value")
                return "DUPLICATE", 0

            delta_qty = qty - old_qty
            delta_value = total - old_value

            if delta_value <= 0:
                raise ValueError("Invalid incremental fill value")

            db.execute(
                "UPDATE order_fill_progress SET cumulative_qty=?, "
                "cumulative_value=? WHERE order_id=?",
                (qty, str(total), order_id)
            )
        else:
            delta_qty = qty
            delta_value = total
            db.execute(
                "INSERT INTO order_fill_progress VALUES (?,?,?,?,?)",
                (order_id, symbol, side, qty, str(total))
            )

        db.execute(
            "INSERT INTO fill_deltas VALUES (?,?,?,?)",
            (order_id, qty, delta_qty, str(delta_value))
        )
        return "NEW_DELTA", delta_qty


def main():
    # In-memory database: no real ledger changes.
    db = sqlite3.connect(":memory:")
    setup(db)

    print("STEP75 | FILL DEDUPLICATION | OFFLINE TEST")

    result = reconcile(
        db, "TEST_ORDER_001", "QQQM", "BUY", 1, "270.00"
    )
    assert result == ("NEW_DELTA", 1)
    print("TEST 1: FIRST FILL - PASS")

    result = reconcile(
        db, "TEST_ORDER_001", "QQQM", "BUY", 1, "270.00"
    )
    assert result == ("DUPLICATE", 0)
    print("TEST 2: DUPLICATE - PASS")

    result = reconcile(
        db, "TEST_ORDER_001", "QQQM", "BUY", 2, "271.00"
    )
    assert result == ("NEW_DELTA", 1)
    print("TEST 3: ADDITIONAL PARTIAL FILL - PASS")

    for name, args in [
        ("DECREASED QUANTITY",
         ("TEST_ORDER_001", "QQQM", "BUY", 1, "270.00")),
        ("CHANGED VALUE",
         ("TEST_ORDER_001", "QQQM", "BUY", 2, "272.00")),
        ("HISTORICAL SEED",
         (SEED_ORDER, "QQQM", "BUY", 1, "276.73")),
        ("WRONG SYMBOL",
         ("TEST_ORDER_002", "TSLA", "BUY", 1, "270.00")),
    ]:
        try:
            reconcile(db, *args)
        except ValueError:
            print(f"TEST {name}: BLOCKED - PASS")
        else:
            raise AssertionError(f"{name} was not blocked")

    progress = db.execute(
        "SELECT cumulative_qty, cumulative_value "
        "FROM order_fill_progress WHERE order_id='TEST_ORDER_001'"
    ).fetchone()

    assert progress == (2, "542.00")
    assert db.execute(
        "SELECT COUNT(*) FROM fill_deltas"
    ).fetchone()[0] == 2

    print("TEST LEDGER: 2 SHARES | $542.00")
    print("RESULT: ALL OFFLINE TESTS PASSED")
    print("REAL LEDGER: UNCHANGED")
    print("ORDER: BLOCKED | ZERO BROKER ORDER CALLS")
    db.close()


if __name__ == "__main__":
    main()
