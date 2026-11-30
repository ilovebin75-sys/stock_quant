"""V245: offline-only durable order execution boundary."""

import sqlite3
from contextlib import closing
from pathlib import Path

from order_journal_v144 import initialize, reserve
from safe_order_adapter_v238 import SafeOrderAdapter


def connect(db):
    return sqlite3.connect(str(db), timeout=10)


def setup(db):
    initialize(db)
    with closing(connect(db)) as con:
        with con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS send_claims_v245 (
                    intent_key TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL
                )
            """)


def execute_offline(db, key):
    adapter = SafeOrderAdapter()

    with closing(connect(db)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "SELECT state FROM intents WHERE intent_key=?",
                (key,)
            ).fetchone()

            if row != ("RESERVED",):
                con.rollback()
                return "DUPLICATE_OR_INVALID_STATE"

            existing = con.execute(
                "SELECT 1 FROM send_claims_v245 WHERE intent_key=?",
                (key,)
            ).fetchone()

            if existing:
                con.rollback()
                return "DUPLICATE_SEND_BLOCKED"

            con.execute(
                """INSERT INTO send_claims_v245
                   (intent_key,state,reason)
                   VALUES (?,?,?)""",
                (key, "CLAIMED", "OFFLINE_ONLY")
            )

            con.execute(
                """UPDATE intents
                   SET state='UNKNOWN'
                   WHERE intent_key=? AND state='RESERVED'""",
                (key,)
            )

            con.commit()
        except BaseException:
            con.rollback()
            raise

    result = adapter.submit(
        symbol="QQQM",
        side="BUY",
        qty=1,
        order_type="LOC",
        price="310.64",
        intent_key=key
    )

    # A fail-closed adapter has no network transport.
    # This state is diagnostic; UNKNOWN remains non-retryable.
    if result.live_order_sent is False and result.status == "BLOCKED":
        with closing(connect(db)) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute(
                    """UPDATE send_claims_v245
                       SET state='BLOCKED_NO_SEND',reason=?
                       WHERE intent_key=? AND state='CLAIMED'""",
                    (result.reason, key)
                )
                con.commit()
            except BaseException:
                con.rollback()
                raise

        return "BLOCKED_NO_SEND"

    return "UNKNOWN_REQUIRES_RECONCILIATION"


def audit(db):
    setup(db)
    key = reserve(
        db,
        trading_day="20261111",
        slot="A",
        side="BUY",
        qty=1
    )

    first = execute_offline(db, key)
    second = execute_offline(db, key)

    with closing(connect(db)) as con:
        claim = con.execute(
            """SELECT state FROM send_claims_v245
               WHERE intent_key=?""",
            (key,)
        ).fetchone()

        intent = con.execute(
            "SELECT state FROM intents WHERE intent_key=?",
            (key,)
        ).fetchone()

    assert first == "BLOCKED_NO_SEND"
    assert second == "DUPLICATE_OR_INVALID_STATE"
    assert claim == ("BLOCKED_NO_SEND",)
    assert intent == ("UNKNOWN",)

    return {
        "first": first,
        "second": second,
        "claim": claim[0],
        "intent": intent[0],
        "broker_orders_sent": 0,
        "live_orders_enabled": False
    }


if __name__ == "__main__":
    import json
    import tempfile

    with tempfile.TemporaryDirectory(prefix="qqqm_v245_") as td:
        result = audit(Path(td) / "offline.sqlite3")

    print(json.dumps(result, indent=2))
    print("V245_PASS")
