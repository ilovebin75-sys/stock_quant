"""
V222: Durable pre-send commit and crash recovery.
Offline only. Temporary SQLite. No broker API.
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


class V222Tests(unittest.TestCase):

    def test_presend_commit_survives_crash(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v222_"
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

            script = r'''
import os
import sqlite3
import sys
from datetime import datetime, timezone

db, key = sys.argv[1:3]

with sqlite3.connect(db) as con:
    con.execute("BEGIN IMMEDIATE")

    row = con.execute(
        "SELECT state FROM intents WHERE intent_key=?",
        (key,)
    ).fetchone()

    assert row == ("RESERVED",)

    now = datetime.now(timezone.utc).isoformat()

    cur = con.execute(
        """
        UPDATE intents
        SET state='UNKNOWN', updated_utc=?
        WHERE intent_key=? AND state='RESERVED'
        """,
        (now, key)
    )

    assert cur.rowcount == 1

    # Commit BEFORE any hypothetical broker call.
    con.execute("COMMIT")

# Simulated crash immediately after durable commit.
# No actual broker call occurs.
os._exit(73)
'''

            result = subprocess.run(
                [sys.executable, "-c", script, str(db), key],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 73)

            # Fresh connection simulates program restart.
            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,)
                ).fetchone()

            self.assertEqual(state, ("UNKNOWN",))

            # Same intent cannot be reserved again.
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

    def test_uncommitted_transition_rolls_back(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v222_"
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

            script = r'''
import os
import sqlite3
import sys

db, key = sys.argv[1:3]

con = sqlite3.connect(db)
con.execute("BEGIN IMMEDIATE")
con.execute(
    "UPDATE intents SET state='UNKNOWN' "
    "WHERE intent_key=? AND state='RESERVED'",
    (key,)
)

# Crash before COMMIT.
os._exit(74)
'''

            result = subprocess.run(
                [sys.executable, "-c", script, str(db), key],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 74)

            with sqlite3.connect(db) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,)
                ).fetchone()

            self.assertEqual(state, ("RESERVED",))

            # RESERVED is also not automatically retryable.
            with self.assertRaises(JournalBlocked):
                reserve(
                    db,
                    trading_day="20261111",
                    slot="A",
                    side="BUY",
                    qty=1,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
