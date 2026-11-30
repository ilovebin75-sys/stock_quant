"""
V220: Offline UNKNOWN persistence and restart safety test.

No broker API.
No live order.
Temporary SQLite database only.
"""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from order_journal_v144 import (
    initialize,
    reserve,
    status,
    JournalBlocked,
)


def mark_unknown(db, key):
    now = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(db) as con:
        con.execute("BEGIN IMMEDIATE")

        row = con.execute(
            "SELECT state FROM intents WHERE intent_key=?",
            (key,),
        ).fetchone()

        if row != ("RESERVED",):
            con.execute("ROLLBACK")
            raise RuntimeError("INVALID_STATE_TRANSITION")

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
            raise RuntimeError("UNKNOWN_TRANSITION_FAILED")

        con.execute("COMMIT")


class V220Tests(unittest.TestCase):

    def test_unknown_survives_restart(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v220_"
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

            mark_unknown(db, key)

            # Simulate a fresh connection after restart.
            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(state, ("UNKNOWN",))

            # The same order must not be reserved again.
            with self.assertRaises(JournalBlocked):
                reserve(
                    db,
                    trading_day="20261111",
                    slot="B",
                    side="BUY",
                    qty=1,
                )

            with sqlite3.connect(db) as con:
                rows = con.execute(
                    "SELECT COUNT(*) FROM intents"
                ).fetchone()[0]

                state_after = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(rows, 1)
            self.assertEqual(state_after, ("UNKNOWN",))

    def test_invalid_transition_blocked(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v220_"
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

            mark_unknown(db, key)

            with self.assertRaises(RuntimeError):
                mark_unknown(db, key)

            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(state, ("UNKNOWN",))


if __name__ == "__main__":
    unittest.main(verbosity=2)
