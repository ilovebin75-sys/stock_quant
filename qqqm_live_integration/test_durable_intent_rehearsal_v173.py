import unittest
from durable_intent_rehearsal_v173 import run

class TestV173(unittest.TestCase):
    def test_isolated_restart(self):
        x = run()
        self.assertTrue(x['isolated_duplicate_reservation_blocked'])
        self.assertTrue(x['isolated_restart_preserved_pending_intents'])
        self.assertFalse(x['safe_to_enable_live_orders'])
        self.assertFalse(x['real_journal_written'])
        self.assertEqual(x['broker_orders_sent'], 0)
