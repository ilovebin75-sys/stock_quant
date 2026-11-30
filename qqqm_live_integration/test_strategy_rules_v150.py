import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'qqqm_live_integration'))
from strategy_rules_v150 import decide, StrategyBlocked

class TestStrategy(unittest.TestCase):
    def case(self, **updates):
        base=dict(shares=8,average_cost_usd='100',latest_completed_close_usd='125',
                  ema20_usd='110',ema60_usd='105',cycle_day=10,
                  take_profit_already_executed=False,available_to_sell=8,
                  has_unresolved_orders=False)
        base.update(updates)
        return decide(**base)
    def test_strong_trend(self):
        self.assertEqual(self.case()['qty'],2)
        self.assertEqual(self.case()['signal'],'TAKE_PROFIT')
    def test_weak_trend(self):
        self.assertEqual(self.case(ema20_usd='100')['qty'],4)
    def test_no_fractional(self):
        self.assertEqual(self.case(shares=1,available_to_sell=1)['qty'],0)
    def test_cycle_end(self):
        self.assertEqual(self.case(cycle_day=40,latest_completed_close_usd='99')['qty'],2)
    def test_tp_priority(self):
        self.assertEqual(self.case(cycle_day=40)['signal'],'TAKE_PROFIT')
    def test_tp_already_executed(self):
        self.assertEqual(self.case(cycle_day=40,take_profit_already_executed=True)['qty'],0)
    def test_unresolved(self):
        with self.assertRaises(StrategyBlocked): self.case(has_unresolved_orders=True)
    def test_available(self):
        with self.assertRaises(StrategyBlocked): self.case(available_to_sell=7)
    def test_invalid_price(self):
        with self.assertRaises(StrategyBlocked): self.case(latest_completed_close_usd='NaN')
    def test_invalid_day(self):
        with self.assertRaises(StrategyBlocked): self.case(cycle_day=41)
    def test_no_sell(self):
        self.assertEqual(self.case(latest_completed_close_usd='110')['signal'],'NO_ACTION')

if __name__=='__main__': unittest.main()
