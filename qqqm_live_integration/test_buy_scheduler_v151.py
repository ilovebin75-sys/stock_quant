import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from buy_scheduler_v151 import session_info, plan_buys, BuyPlanBlocked
NY=ZoneInfo('America/New_York')
class TestPlanner(unittest.TestCase):
 def test_session(self):
  x=session_info(datetime(2026,11,10,15,30,tzinfo=NY),'2026-11-10');self.assertEqual(x['cycle_day'],1)
 def test_holiday(self):
  self.assertFalse(session_info(datetime(2026,11,26,12,tzinfo=NY))['is_trading_session'])
 def test_weekend(self):
  self.assertFalse(session_info(datetime(2026,11,14,12,tzinfo=NY))['is_trading_session'])
 def test_limits(self):
  x=plan_buys(avg_cost_usd='276.73',reference_price_usd='300',now=datetime(2026,11,10,15,30,tzinfo=NY),first_live_date='2026-11-10');self.assertEqual(x['a']['reference_limit_usd'],'330.00');self.assertEqual(x['b']['limit_usd'],'275.73');self.assertFalse(x['submission_allowed'])
 def test_no_start(self):
  with self.assertRaises(BuyPlanBlocked):plan_buys(avg_cost_usd=276,reference_price_usd=300,now=datetime(2026,11,10,tzinfo=NY),first_live_date=None)
 def test_unresolved(self):
  with self.assertRaises(BuyPlanBlocked):plan_buys(avg_cost_usd=276,reference_price_usd=300,now=datetime(2026,11,10,tzinfo=NY),first_live_date='2026-11-10',unresolved_orders=True)
if __name__=='__main__': unittest.main()
