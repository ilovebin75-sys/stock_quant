"""
V221: Offline crash recovery rehearsal.
No broker access. Temporary SQLite only.
"""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from order_journal_v144 import (
    initialize,
    reserve,
    JournalBlocked,
)


class CrashRecoveryTests(unittest.TestCase):

    def simulate_crash(self, db, stage):
        script = r'''
import os
import sqlite3
import sys

db = sys.argv[1]
stage = sys.argv[2]

with sqlite3.connect(db) as con:
    con.execute("BEGIN IMMEDIATE")
    row = con.execute(
        "SELECT intent_key, state FROM intents"
    ).fetchone()

    assert row is not None
    assert row[1] == "RESERVED"

    if stage == "before_send":
        # Crash before external transmission.
        os._exit(71)

    if stage == "after_send":
        # Simulated external send boundary.
        # No actual broker request is made.
        con.execute(
            "UPDATE intents SET state='UNKNOWN' "
            "WHERE intent_key=?",
            (row[0],)
        )
        con.execute("COMMIT")
        os._exit(72)

    raise RuntimeError("INVALID_STAGE")
'''
        result = subprocess.run(
            [sys.executable, "-c", script, str(db), stage],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode

    def run_case(self, stage, expected_state):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v221_"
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

            exit_code = self.simulate_crash(db, stage)
            self.assertIn(exit_code, (71, 72))

            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(state, (expected_state,))

            with self.assertRaises(JournalBlocked):
                reserve(
                    db,
                    trading_day="20261111",
                    slot="B",
                    side="BUY",
                    qty=1,
                )

            with sqlite3.connect(db) as con:
                count = con.execute(
                    "SELECT COUNT(*) FROM intents"
                ).fetchone()[0]

            self.assertEqual(count, 1)

    def test_crash_before_send(self):
        self.run_case("before_send", "RESERVED")

    def test_crash_after_send(self):
        self.run_case("after_send", "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
