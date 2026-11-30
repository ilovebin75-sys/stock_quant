import unittest
from cumulative_replay_v160 import replay, audit_initial, ReplayBlocked

def row(q, p, no='000042873', side='매수'):
    return {'ord_no':no,'stk_cd':'QQQM','slby_tp_nm':side,'cntr_qty':str(q),'cntr_uv':str(p)}

class ReplayTests(unittest.TestCase):
    def test_partial_deltas_and_repeated_snapshot(self):
        r=replay([row(1,'100'),row(1,'100'),row(3,'110')],3,order_no='000042873')
        self.assertEqual([x['delta_qty'] for x in r['new_deltas']],[1,2])
        self.assertEqual(r['checkpoint_notional_usd'],'330')
    def test_restart_checkpoint_idempotence(self):
        r=replay([row(3,'110')],3,order_no='000042873',prior_filled=3,prior_notional='330')
        self.assertEqual(r['new_deltas'],[])
    def test_restart_additional_fill(self):
        r=replay([row(3,'110')],3,order_no='000042873',prior_filled=1,prior_notional='100')
        self.assertEqual(r['new_deltas'][0]['delta_notional_usd'],'230')
    def test_initial(self):
        r=audit_initial({'return_code':0,'result_list':[row(1,'276.73')]},[row(1,'276.73')])
        self.assertFalse(r['safe_to_enable_live_orders'])
    def test_sell(self):
        r=replay([row(1,'300',side='매도')],2,order_no='000042873',side='SELL')
        self.assertEqual(r['checkpoint_filled_qty'],1)
    def test_reject_decrease(self):
        with self.assertRaises(ReplayBlocked): replay([row(2,100),row(1,100)],3,order_no='000042873')
    def test_reject_conflicting_same_qty(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,100),row(1,101)],3,order_no='000042873')
    def test_reject_overfill(self):
        with self.assertRaises(ReplayBlocked): replay([row(3,100)],2,order_no='000042873')
    def test_reject_wrong_order(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,100,'other')],2,order_no='000042873')
    def test_reject_wrong_side(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,100,'000042873','매도')],2,order_no='000042873')
    def test_reject_negative(self):
        with self.assertRaises(ReplayBlocked): replay([row(-1,100)],2,order_no='000042873')
    def test_reject_invalid_price(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,'NaN')],2,order_no='000042873')
    def test_reject_bad_prior(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,100)],2,order_no='000042873',prior_filled=0,prior_notional='10')
    def test_reject_decreasing_notional(self):
        with self.assertRaises(ReplayBlocked): replay([row(1,100),row(2,40)],3,order_no='000042873')
    def test_reject_duplicate_initial(self):
        with self.assertRaises(ReplayBlocked): audit_initial({'return_code':0,'result_list':[row(1,'276.73')]*2},[row(1,'276.73')])
    def test_reject_unverified_response(self):
        with self.assertRaises(ReplayBlocked): audit_initial({'return_code':-1,'result_list':[row(1,'276.73')]},[row(1,'276.73')])
if __name__=='__main__': unittest.main()
