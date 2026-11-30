import json, unittest
from pathlib import Path
from copy import deepcopy
from loc_preflight_v186 import audit,PreflightBlocked
FIX=json.loads((Path(__file__).parent/'fixture_preflight_v186.json').read_text())
class TestV186(unittest.TestCase):
 def test_offline_safe(self):
  x=audit(**FIX)
  self.assertEqual(x['status'],'V186_OFFLINE_PRETRADE_GUARDS_VERIFIED')
  self.assertFalse(x['safe_to_enable_live_orders'])
  self.assertEqual(x['cash_d0_usd'],'25.430')
 def test_wrong_symbol(self):
  x=deepcopy(FIX);x['quote']['stk_cd']='TSLA'
  with self.assertRaises(PreflightBlocked):audit(**x)
 def test_bad_cash(self):
  x=deepcopy(FIX);x['cash']['result_list'][0]['fc_entra']='894.02'
  with self.assertRaises(PreflightBlocked):audit(**x)
 def test_missing_open_order_proof(self):
  x=deepcopy(FIX);x['open_orders']={'return_code':0,'result_list':[]}
  with self.assertRaises(PreflightBlocked):audit(**x)
 def test_crossed_market(self):
  x=deepcopy(FIX);x['quote']['buy_1bid']='300'
  with self.assertRaises(PreflightBlocked):audit(**x)
 def test_dryrun_tamper(self):
  x=deepcopy(FIX);x['dryrun']['order']['quantity']='2'
  with self.assertRaises(PreflightBlocked):audit(**x)
if __name__=='__main__':unittest.main()
