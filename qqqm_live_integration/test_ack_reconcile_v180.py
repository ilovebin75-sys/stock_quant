import unittest
from ack_reconcile_v180 import run, broker_candidate

class V180Tests(unittest.TestCase):
    def test_isolated_rehearsal(self):
        r = run()
        self.assertEqual(r['status'], 'V180_ISOLATED_ACK_BROKER_CORRELATION_FAIL_CLOSED_VERIFIED')
        self.assertFalse(r['safe_to_enable_live_orders'])
        self.assertEqual(r['broker_orders_sent'], 0)

    def test_missing_broker_rows_fail_closed(self):
        self.assertEqual(broker_candidate({}, None, '000099991'), 'BROKER_ROWS_OR_ORDER_NUMBER_INVALID')
