"""
V219: Offline-only QQQM transport rehearsal.

No broker imports.
No network access.
No live orders.
No production database writes.
"""

import sqlite3
import tempfile
from pathlib import Path

from order_journal_v144 import initialize, reserve, status


class MockTransportBlocked(Exception):
    pass


class OfflineTransport:
    def __init__(self):
        self.attempts = []

    def submit(self, *, intent_key, symbol, side, qty):
        if symbol != "QQQM":
            raise MockTransportBlocked("SYMBOL_NOT_ALLOWED")

        if side not in ("BUY", "SELL"):
            raise MockTransportBlocked("SIDE_NOT_ALLOWED")

        if type(qty) is not int or qty < 1:
            raise MockTransportBlocked("INVALID_QUANTITY")

        self.attempts.append(intent_key)

        return {
            "status": "UNKNOWN",
            "broker_order_no": None,
            "authenticated_ack": False,
            "auto_retry_allowed": False,
            "live_order_sent": False,
        }


def run():
    with tempfile.TemporaryDirectory(prefix="qqqm_v219_") as td:
        db = Path(td) / "isolated.sqlite3"

        initialize(db)

        key = reserve(
            db,
            trading_day="20261111",
            slot="B",
            side="BUY",
            qty=1,
        )

        transport = OfflineTransport()

        result = transport.submit(
            intent_key=key,
            symbol="QQQM",
            side="BUY",
            qty=1,
        )

        assert result["status"] == "UNKNOWN"
        assert result["auto_retry_allowed"] is False
        assert result["live_order_sent"] is False
        assert len(transport.attempts) == 1

        with sqlite3.connect(db) as con:
            row = con.execute(
                "SELECT state FROM intents WHERE intent_key=?",
                (key,),
            ).fetchone()

        assert row == ("RESERVED",)

        return {
            "status": "V219_OFFLINE_MOCK_PASS",
            "mock_attempts": len(transport.attempts),
            "journal_state": row[0],
            "broker_orders_sent": 0,
            "production_db_modified": False,
            "live_orders_enabled": False,
        }


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=2))
