"""
V223: Offline transport + durable journal integration.

No Kiwoom API.
No live orders.
Temporary SQLite only.
"""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from order_journal_v144 import (
    initialize,
    reserve,
    JournalBlocked,
)
from mock_transport_v219 import OfflineTransport


def presend_commit(db, key):
    now = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(db) as con:
        con.execute("BEGIN IMMEDIATE")

        cur = con.execute(
            """
            UPDATE intents
            SET state='UNKNOWN', updated_utc=?
            WHERE intent_key=? AND state='RESERVED'
            """,
            (now, key),
        )

        if cur.rowcount != 1:
            con.execute("ROLLBACK")
            raise RuntimeError("PRESEND_COMMIT_BLOCKED")

        con.execute("COMMIT")


def submit_offline(db, key, transport):
    # Persistent UNKNOWN must exist before any simulated send.
    with sqlite3.connect(db) as con:
        state = con.execute(
            "SELECT state FROM intents WHERE intent_key=?",
            (key,),
        ).fetchone()

    if state != ("UNKNOWN",):
        raise RuntimeError("PRESEND_STATE_NOT_COMMITTED")

    return transport.submit(
        intent_key=key,
        symbol="QQQM",
        side="BUY",
        qty=1,
    )


class V223Tests(unittest.TestCase):

    def test_presend_and_mock_transport(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v223_"
        ) as td:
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

            presend_commit(db, key)

            result = submit_offline(db, key, transport)

            self.assertEqual(result["status"], "UNKNOWN")
            self.assertFalse(result["live_order_sent"])
            self.assertEqual(len(transport.attempts), 1)

            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(state, ("UNKNOWN",))

            with self.assertRaises(JournalBlocked):
                reserve(
                    db,
                    trading_day="20261111",
                    slot="B",
                    side="BUY",
                    qty=1,
                )

    def test_submit_without_presend_commit_blocked(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v223_"
        ) as td:
            db = Path(td) / "isolated.sqlite3"
            initialize(db)

            key = reserve(
                db,
                trading_day="20261111",
                slot="A",
                side="BUY",
                qty=1,
            )

            transport = OfflineTransport()

            with self.assertRaises(RuntimeError):
                submit_offline(db, key, transport)

            self.assertEqual(len(transport.attempts), 0)

    def test_second_presend_commit_blocked(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v223_"
        ) as td:
            db = Path(td) / "isolated.sqlite3"
            initialize(db)

            key = reserve(
                db,
                trading_day="20261111",
                slot="B",
                side="BUY",
                qty=1,
            )

            presend_commit(db, key)

            with self.assertRaises(RuntimeError):
                presend_commit(db, key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
