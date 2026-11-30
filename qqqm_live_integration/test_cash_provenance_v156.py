import unittest
from cash_provenance_v156 import inspect, audit

class TestCash(unittest.TestCase):
    def setUp(self):
        self.cash={'return_code':0,'result_list':[{'crnc_code':'USD','fc_entra':'25.43','fc_ord_alowa':'894.01'}]}
        self.orderable={'ord_alowa_100':'894.01','pred_rebuy_alowa_100':'868.58','fc_entra':'25.43'}
    def test_reconciles_but_not_settled(self):
        r=inspect(self.cash,{'return_code':0,'result_list':[]},self.orderable)
        self.assertTrue(r['reported_components_arithmetic_match'])
        self.assertFalse(r['settled_cash_verified'])
    def test_mismatch(self):
        self.orderable['pred_rebuy_alowa_100']='800'
        self.assertFalse(inspect(self.cash,None,self.orderable)['reported_components_arithmetic_match'])
    def test_missing_cash(self):
        self.assertFalse(inspect({},None,self.orderable)['cash_source_verified'])
    def test_duplicate_usd(self):
        self.cash['result_list']*=2
        self.assertEqual(inspect(self.cash,None,self.orderable)['reason'],'USD_CASH_ROW_NOT_UNIQUE')
    def test_read_only_call_targets(self):
        calls=[]
        def run(args):
            calls.append(args)
            return (self.cash if args[-1]=='cash' else {'return_code':0}),None
        q={'queries':{'B_limit':{'orderable_amount_100_usd':'894.01','pred_rebuy_amount_100_usd':'868.58','usd_deposit_usd':'25.43'},
                      'A_LOC_reference_only':{'orderable_amount_100_usd':'894.01','pred_rebuy_amount_100_usd':'868.58','usd_deposit_usd':'25.43'}}}
        result=audit(run,q)
        self.assertEqual([c[-1] for c in calls],['cash','cash-detail'])
        self.assertFalse(result['live_order_eligible'])

if __name__=='__main__': unittest.main()
