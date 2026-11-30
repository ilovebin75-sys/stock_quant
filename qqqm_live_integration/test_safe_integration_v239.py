"""
V239: Durable journal + fail-closed adapter integration.
Offline only. No broker API.
"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from order_journal_v144 import initialize, reserve
from test_single_send_v224 import (
    create_claim_table,
    claim_send_once,
)
from safe_order_adapter_v238 import SafeOrderAdapter


def guarded_submit(db, key, adapter):
    if not claim_send_once(db, key):
        raise RuntimeError("DUPLICATE_SEND_BLOCKED")

    return adapter.submit(
        symbol="QQQM",
        side="BUY",
        qty=1,
        order_type="LOC",
        price="300.00",
        intent_key=key,
    )


class V239Tests(unittest.TestCase):

    def test_first_request_blocked_by_adapter(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v239_"
        ) as td:
            db = Path(td) / "isolated.sqlite3"
            initialize(db)
            create_claim_table(db)

            key = reserve(
                db,
                trading_day="20261111",
                slot="A",
                side="BUY",
                qty=1,
            )

            adapter = SafeOrderAdapter()
            result = guarded_submit(db, key, adapter)

            self.assertEqual(result.status, "BLOCKED")
            self.assertEqual(
                result.reason, "LIVE_ORDERS_DISABLED"
            )
            self.assertFalse(result.live_order_sent)
            self.assertFalse(result.retry_allowed)
            self.assertEqual(adapter.attempts, 1)

            with closing(sqlite3.connect(db)) as con:
                state = con.execute(
                    "SELECT state FROM intents WHERE intent_key=?",
                    (key,),
                ).fetchone()

                claims = con.execute(
                    "SELECT COUNT(*) FROM send_claims_v224"
                ).fetchone()[0]

            self.assertEqual(state, ("UNKNOWN",))
            self.assertEqual(claims, 1)

    def test_second_request_blocked(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v239_"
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

            adapter = SafeOrderAdapter()
            guarded_submit(db, key, adapter)

            with self.assertRaisesRegex(
                RuntimeError, "DUPLICATE_SEND_BLOCKED"
            ):
                guarded_submit(db, key, adapter)

            self.assertEqual(adapter.attempts, 1)

    def test_restart_blocks_repeated_request(self):
        with tempfile.TemporaryDirectory(
            prefix="qqqm_v239_"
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

            first_adapter = SafeOrderAdapter()
            guarded_submit(db, key, first_adapter)

            restarted_adapter = SafeOrderAdapter()

            with self.assertRaisesRegex(
                RuntimeError, "DUPLICATE_SEND_BLOCKED"
            ):
                guarded_submit(db, key, restarted_adapter)

            self.assertEqual(restarted_adapter.attempts, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
