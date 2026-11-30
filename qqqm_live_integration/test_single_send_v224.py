from contextlib import closing
"""
V224: Offline single-send claim test.
Temporary SQLite only. No broker API.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from order_journal_v144 import initialize, reserve
from mock_transport_v219 import OfflineTransport


def create_claim_table(db):
    with closing(sqlite3.connect(db)) as connection:
        with connection as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS send_claims_v224 (
                    intent_key TEXT PRIMARY KEY,
                    claimed_utc TEXT NOT NULL
                        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                )
            """)


def claim_send_once(db, key):
    with closing(sqlite3.connect(db, timeout=10)) as connection:
        with connection as con:
            con.execute("BEGIN IMMEDIATE")

            row = con.execute(
                "SELECT state FROM intents WHERE intent_key=?",
                (key,)
            ).fetchone()

            if row != ("RESERVED",):
                con.execute("ROLLBACK")
                return False

            existing = con.execute(
                "SELECT 1 FROM send_claims_v224 WHERE intent_key=?",
                (key,)
            ).fetchone()

            if existing:
                con.execute("ROLLBACK")
                return False

            con.execute(
                "INSERT INTO send_claims_v224(intent_key) VALUES(?)",
                (key,)
            )

            cur = con.execute(
                "UPDATE intents SET state='UNKNOWN' "
                "WHERE intent_key=? AND state='RESERVED'",
                (key,)
            )

            if cur.rowcount != 1:
                con.execute("ROLLBACK")
                return False

            con.execute("COMMIT")
            return True


def send_once(db, key, transport):
    if not claim_send_once(db, key):
        raise RuntimeError("DUPLICATE_SEND_BLOCKED")

    return transport.submit(
        intent_key=key,
        symbol="QQQM",
        side="BUY",
        qty=1,
    )


class V224Tests(unittest.TestCase):

    def make_db(self, td):
        db = Path(td) / "isolated.sqlite3"
        initialize(db)
        create_claim_table(db)

        key = reserve(
            db,
            trading_day="20261111",
            slot="B",
            side="BUY",
            qty=1,
        )

        return db, key

    def test_first_send_only(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v224_"
        ) as td:
            db, key = self.make_db(td)
            transport = OfflineTransport()

            result = send_once(db, key, transport)

            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(len(transport.attempts), 1)

            with self.assertRaisesRegex(
                RuntimeError, "DUPLICATE_SEND_BLOCKED"
            ):
                send_once(db, key, transport)

            self.assertEqual(len(transport.attempts), 1)

    def test_restart_blocks_second_send(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v224_"
        ) as td:
            db, key = self.make_db(td)

            first = OfflineTransport()
            send_once(db, key, first)

            restarted = OfflineTransport()

            with self.assertRaisesRegex(
                RuntimeError, "DUPLICATE_SEND_BLOCKED"
            ):
                send_once(db, key, restarted)

            self.assertEqual(len(restarted.attempts), 0)

            with closing(sqlite3.connect(db)) as connection:
                with connection as con:
                    state = con.execute(
                        "SELECT state FROM intents WHERE intent_key=?",
                        (key,)
                    ).fetchone()

                    claims = con.execute(
                        "SELECT COUNT(*) FROM send_claims_v224"
                    ).fetchone()[0]

            self.assertEqual(state, ("UNKNOWN",))
            self.assertEqual(claims, 1)

    def test_unknown_without_claim_blocks_send(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v224_"
        ) as td:
            db, key = self.make_db(td)

            with closing(sqlite3.connect(db)) as connection:
                with connection as con:
                    con.execute(
                        "UPDATE intents SET state='UNKNOWN' "
                        "WHERE intent_key=?",
                        (key,)
                    )

            transport = OfflineTransport()

            with self.assertRaisesRegex(
                RuntimeError, "DUPLICATE_SEND_BLOCKED"
            ):
                send_once(db, key, transport)

            self.assertEqual(len(transport.attempts), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
