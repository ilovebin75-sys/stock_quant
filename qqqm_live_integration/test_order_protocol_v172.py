import unittest
from order_protocol_v172 import request, classify_ack, audit

class ProtocolTests(unittest.TestCase):
    def test_a(self):
        self.assertEqual(request('BUY','A',1,'304.71',1,'20261111')['order_type'],'loc')
    def test_b(self):
        self.assertEqual(request('BUY','B',1,'275.73',40,'20261111')['order_type'],'limit')
    def test_determinism(self):
        self.assertEqual(request('BUY','A',1,'304.71',1,'20261111'),request('BUY','A',1,'304.71',1,'20261111'))
    def test_distinct(self):
        self.assertNotEqual(request('BUY','A',1,'304.71',1,'20261111')['intent_key'],request('BUY','B',1,'275.73',1,'20261111')['intent_key'])
    def test_reject_sell(self):
        with self.assertRaises(ValueError): request('SELL','A',1,'300',1,'20261111')
    def test_reject_quantity(self):
        with self.assertRaises(ValueError): request('BUY','A',2,'300',1,'20261111')
    def test_reject_price(self):
        with self.assertRaises(ValueError): request('BUY','A',1,'NaN',1,'20261111')
    def test_reject_cycle(self):
        with self.assertRaises(ValueError): request('BUY','A',1,'300',41,'20261111')
    def test_ack_unknown(self):
        self.assertFalse(classify_ack(None,'a'*64)['auto_retry_allowed'])
    def test_ack_sample_not_authenticated(self):
        r=classify_ack({'return_code':0,'ord_no':'000042873'},'a'*64)
        self.assertTrue(r['ack_schema_parseable'])
        self.assertFalse(r['ack_authenticated'])
    def test_audit(self):
        self.assertFalse(audit()['safe_to_enable_live_orders'])

if __name__ == '__main__': unittest.main()
