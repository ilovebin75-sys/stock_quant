import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from broker_preflight_v152 import positive, quote_audit

class TestBrokerPreflight(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,10,12,0,tzinfo=ZoneInfo('America/New_York'))
        self.row={'return_code':0,'stk_cd':'QQQM','dt':'20261110','fpr_sel_bid':'+277.20','fpr_buy_bid':'+277.10'}
    def test_positive(self):
        self.assertEqual(str(positive('+277.20')),'277.20')
        for value in ('-1','0','NaN','Infinity',None): self.assertIsNone(positive(value))
    def test_consistent_snapshot_still_not_trade_verified(self):
        r=quote_audit(self.row,self.now)
        self.assertTrue(r['quote_snapshot_consistent'])
        self.assertFalse(r['market_price_verified'])
    def test_wrong_symbol(self):
        r=quote_audit({**self.row,'stk_cd':'TSLA'},self.now)
        self.assertFalse(r['quote_snapshot_consistent'])
    def test_stale(self):
        r=quote_audit({**self.row,'dt':'20261109'},self.now)
        self.assertFalse(r['quote_snapshot_consistent'])
    def test_crossed(self):
        r=quote_audit({**self.row,'fpr_sel_bid':'276'},self.now)
        self.assertFalse(r['quote_snapshot_consistent'])
    def test_no_payload(self):
        self.assertFalse(quote_audit(None,self.now)['query_success'])

if __name__=='__main__': unittest.main()
