from contextlib import closing
"""
V225: Concurrent send-claim test.
Offline only. No Kiwoom API or real orders.
"""

import multiprocessing as mp
import sqlite3
import tempfile
import unittest
from pathlib import Path

from order_journal_v144 import initialize, reserve
from test_single_send_v224 import create_claim_table, claim_send_once


def worker(db, key, start_event, result_queue):
    start_event.wait(timeout=10)
    try:
        claimed = claim_send_once(db, key)
        result_queue.put("CLAIMED" if claimed else "BLOCKED")
    except Exception as exc:
        result_queue.put("ERROR:" + type(exc).__name__)


class V225Tests(unittest.TestCase):

    def test_two_processes_one_claim(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v225_"
        ) as td:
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

            ctx = mp.get_context("spawn")
            start_event = ctx.Event()
            result_queue = ctx.Queue()

            processes = [
                ctx.Process(
                    target=worker,
                    args=(str(db), key, start_event, result_queue)
                )
                for _ in range(2)
            ]

            for process in processes:
                process.start()

            start_event.set()

            results = [
                result_queue.get(timeout=15)
                for _ in processes
            ]

            for process in processes:
                process.join(timeout=10)
                self.assertEqual(process.exitcode, 0)

            self.assertEqual(
                sorted(results),
                ["BLOCKED", "CLAIMED"]
            )

            with closing(sqlite3.connect(db)) as connection:
                with connection as con:
                    state = con.execute(
                        "SELECT state FROM intents WHERE intent_key=?",
                        (key,)
                    ).fetchone()

                    count = con.execute(
                        "SELECT COUNT(*) FROM send_claims_v224"
                    ).fetchone()[0]

            self.assertEqual(state, ("UNKNOWN",))
            self.assertEqual(count, 1)

            print("\nV225_RESULTS:", sorted(results))
            print("JOURNAL_STATE:", state[0])
            print("SEND_CLAIMS:", count)
            print("BROKER_ORDERS_SENT:", 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
