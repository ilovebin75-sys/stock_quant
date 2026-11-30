import unittest
from live_gate_v188 import inspect_open_orders,evaluate
class V188Tests(unittest.TestCase):
 def test_empty_571758(self):
  self.assertEqual(inspect_open_orders(20,'','[2000](571758:해당 계좌의미체결내역이 없습니다.)')[0],'NO_OPEN_ORDERS_REPORTED')
 def test_other_error(self):
  self.assertEqual(inspect_open_orders(20,'','timeout')[0],'OPEN_ORDERS_QUERY_FAILED')
 def test_empty_success(self):
  self.assertEqual(inspect_open_orders(0,'{"return_code":0,"result_list":[]}', '')[0],'NO_OPEN_ORDERS_REPORTED')
 def test_open_orders(self):
  self.assertEqual(inspect_open_orders(0,'{"return_code":0,"result_list":[{"ord_no":"1"}]}','')[0],'OPEN_ORDERS_PRESENT')
 def test_missing_schema(self):
  self.assertEqual(inspect_open_orders(0,'{"return_code":0}','')[0],'OPEN_ORDERS_SCHEMA_UNKNOWN')
 def test_gate_blocks(self):
  snap={'capture_ended_new_york':'2026-11-10T15:51:51-05:00','cash_d0_date':'20261110','cash_d0_usd':'25.430','quote_date':'20261110','quote_ask_usd':'278.3200','blocking_reasons':[]}
  result=evaluate(snap,'NO_OPEN_ORDERS_REPORTED',None)
  self.assertIn('D0_CASH_BELOW_ONE_SHARE_ASK',result['blocking_reasons'])
  self.assertFalse(result['safe_to_enable_live_orders'])
 def test_open_order_blocks(self):
  snap={'capture_ended_new_york':'2026-11-10T15:51:51-05:00','cash_d0_date':'20261110','cash_d0_usd':'999','quote_date':'20261110','quote_ask_usd':'278','blocking_reasons':[]}
  self.assertIn('OPEN_ORDERS_PRESENT',evaluate(snap,'OPEN_ORDERS_PRESENT',1)['blocking_reasons'])
if __name__=='__main__':unittest.main()
