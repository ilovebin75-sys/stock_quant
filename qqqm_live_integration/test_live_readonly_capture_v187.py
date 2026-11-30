import unittest
from datetime import datetime,timezone
from live_readonly_capture_v187 import evaluate, COMMANDS
class V187Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,11,20,0,tzinfo=timezone.utc)
  self.data={"cash":{"return_code":0,"result_list":[{"crnc_code":"USD","fc_entra":"25.43","fc_ord_alowa":"894.01"}]},"detail":{"return_code":0,"d0_setl_dt":"20261111","d0_usd_fx_entr":"25.43","d1_usd_fx_entr":"894.02","d1_usd_sell_excta":"868.59"},"quote":{"return_code":0,"stk_cd":"QQQM","stex_tp":"ND","dt":"20261111","bid_tm":"15:45","buy_1bid":"-277.27","sel_1bid":"-277.29","buy_1bid_req":"90","sel_1bid_req":"740"}}
 def check(self):return evaluate(self.data,self.now,self.now)
 def test_never_authorize(self):self.assertFalse(self.check()["safe_to_enable_live_orders"])
 def test_cash_not_authenticated(self):self.assertIn("SETTLED_CASH_PROVENANCE_UNAUTHENTICATED",self.check()["blocking_reasons"])
 def test_quote_time_unverified(self):self.assertIn("QUOTE_TIMESTAMP_TIMEZONE_UNAUTHENTICATED",self.check()["blocking_reasons"])
 def test_stale_date(self):
  self.data["quote"]["dt"]="20261110";self.assertIn("QUOTE_DATE_NOT_CURRENT_NY",self.check()["blocking_reasons"])
 def test_cash_mismatch(self):
  self.data["detail"]["d1_usd_fx_entr"]="900";self.assertIn("CASH_SETTLEMENT_INCONSISTENT",self.check()["blocking_reasons"])
 def test_broker_error(self):
  self.data["quote"]={"return_code":"CLI_ERROR"};self.assertEqual(self.check()["status"],"V187_READONLY_CAPTURE_INCOMPLETE")
 def test_no_order_subcommands(self):
  self.assertTrue(all("orders" not in x and "--confirm" not in x for x in COMMANDS.values()))
if __name__=="__main__":unittest.main()
