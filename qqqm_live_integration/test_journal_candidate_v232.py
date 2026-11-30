import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CANDIDATE = ROOT / "order_journal_v231_candidate.py"

spec = importlib.util.spec_from_file_location(
    "journal_candidate_v231", CANDIDATE
)
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)


class JournalCandidateTests(unittest.TestCase):

    def test_reserve_commit_and_duplicate_block(self):
        with tempfile.TemporaryDirectory(prefix="qqqm_v232_") as td:
            db = Path(td) / "isolated.sqlite3"
            journal.initialize(db)

            key = journal.reserve(
                db,
                trading_day="20261111",
                slot="B",
                side="BUY",
                qty=1,
            )

            with sqlite3.connect(db) as con:
                row = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

            self.assertEqual(row, ("RESERVED",))

            with self.assertRaises(journal.JournalBlocked):
                journal.reserve(
                    db,
                    trading_day="20261111",
                    slot="B",
                    side="BUY",
                    qty=1,
                )

    def test_read_only_connection_closes(self):
        with tempfile.TemporaryDirectory(prefix="qqqm_v232_") as td:
            db = Path(td) / "isolated.sqlite3"
            journal.initialize(db)

            wrapper = journal._connect(db, read_only=True)

            with wrapper as con:
                result = con.execute(
                    "SELECT COUNT(*) FROM intents"
                ).fetchone()[0]

            self.assertEqual(result, 0)

            with self.assertRaises(sqlite3.ProgrammingError):
                con.execute("SELECT 1")

    def test_rollback_and_connection_close(self):
        with tempfile.TemporaryDirectory(prefix="qqqm_v232_") as td:
            db = Path(td) / "isolated.sqlite3"
            journal.initialize(db)

            wrapper = journal._connect(db)

            with self.assertRaisesRegex(
                RuntimeError, "SIMULATED_FAILURE"
            ):
                with wrapper as con:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute(
                        "CREATE TABLE rollback_probe "
                        "(id INTEGER PRIMARY KEY, value TEXT)"
                    )
                    con.execute(
                        "INSERT INTO rollback_probe(id, value) "
                        "VALUES (1, 'TEST')"
                    )
                    raise RuntimeError("SIMULATED_FAILURE")

            with sqlite3.connect(db) as con:
                count = con.execute(
                    "SELECT COUNT(*) FROM sqlite_master "
                    "WHERE type='table' AND name='rollback_probe'"
                ).fetchone()[0]

            self.assertEqual(count, 0)

            with self.assertRaises(sqlite3.ProgrammingError):
                wrapper.connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
