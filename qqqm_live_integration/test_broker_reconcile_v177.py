import copy, json, unittest
from pathlib import Path
from broker_reconcile_v177 import reconcile
BASE=json.loads((Path(__file__).parent/'fixtures_v177/historical_qqqm.json').read_text())
class TestV177(unittest.TestCase):
 def test_valid(self): self.assertEqual(reconcile(copy.deepcopy(BASE))['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_missing_fills(self):
  x=copy.deepcopy(BASE); x['order_fills_daily']['result_list']=[]; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_partial(self):
  x=copy.deepcopy(BASE); x['order_fills_daily']['result_list'][0]['cntr_qty']='0'; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_unknown_error(self):
  x=copy.deepcopy(BASE); x['open_orders']['error_code']=571759; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_open_order(self):
  x=copy.deepcopy(BASE); x['open_orders']={'return_code':0,'result_list':[{'ord_no':'other'}]}; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_bad_price(self):
  x=copy.deepcopy(BASE); x['orders_by_period']['result_list'][0]['cntr_uv']='275'; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
 def test_malformed(self):
  x=copy.deepcopy(BASE); x['orders_by_period']['return_code']=1; self.assertNotEqual(reconcile(x)['status'],'V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED')
if __name__=='__main__': unittest.main()
