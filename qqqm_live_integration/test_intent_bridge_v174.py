import unittest
from intent_bridge_v174 import run, journal_key_for, BridgeBlocked
from order_protocol_v172 import request

class BridgeTests(unittest.TestCase):
    def test_rehearsal(self):
        self.assertEqual(run()['status'],'V174_ISOLATED_INTENT_KEY_BRIDGE_VERIFIED')
    def test_key(self):
        r=request('BUY','B',1,'275.73',1,'20261111')
        self.assertEqual(journal_key_for(r),'qqqm_ab_01:20261111:B')
    def test_modified_hash(self):
        r=request('BUY','A',1,'304.71',1,'20261111')
        r['intent_key']='0'*64
        with self.assertRaises(BridgeBlocked): journal_key_for(r)
    def test_wrong_symbol(self):
        r=request('BUY','A',1,'304.71',1,'20261111')
        r['symbol']='TSLA'
        with self.assertRaises(BridgeBlocked): journal_key_for(r)
if __name__=='__main__': unittest.main()
