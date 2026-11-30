import unittest
from broker_preflight_v153 import cash_audit, quote_audit, audit
class V153Tests(unittest.TestCase):
    def test_cash(self):
        x=cash_audit({'return_code':0,'result_list':[{'crnc_code':'USD','fc_entra':'25.43','fc_pymn_alowa':'25.43','fc_ord_alowa':'894.01'}]})
        self.assertEqual(x['usd_orderable_reported'],'894.01')
        self.assertFalse(x['cash_verified'])
    def test_ambiguous_usd(self):
        self.assertFalse(cash_audit({'return_code':0,'result_list':[{'crnc_code':'USD'},{'crnc_code':'USD'}]})['cash_verified'])
    def test_quote_negative_sign(self):
        x=quote_audit({'return_code':0,'stk_cd':'QQQM','stex_tp':'ND','curr_unit':'USD','cur_prc':'-278.4374'})
        self.assertEqual(x['last_price_magnitude_usd'],'278.4374')
        self.assertFalse(x['market_price_verified'])
    def test_query_uses_exchange(self):
        calls=[]
        def fake(args):
            calls.append(args)
            return {'return_code':0,'result_list':[]},None
        x=audit(fake)
        self.assertIn('--exchange',calls[1]); self.assertIn('NASDAQ',calls[1])
        self.assertFalse(x['live_order_eligible'])
if __name__=='__main__':unittest.main()
