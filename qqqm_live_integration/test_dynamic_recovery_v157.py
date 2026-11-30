import unittest
from dynamic_recovery_v157 import project_history, audit, RecoveryBlocked

def row(no, date, side, qty, filled, price, rem=0, cancel=0):
    return dict(stk_cd='QQQM',ord_no=no,ord_dt=date,slby_tp_nm=side,
                ord_qty=str(qty),cntr_qty=str(filled),cntr_uv=str(price),
                ord_remnq=str(rem),cncl_qty=str(cancel))

INITIAL=row('000042873','20261105','매수',1,1,'276.73')
class TestRecovery(unittest.TestCase):
    def test_initial(self):
        self.assertEqual(audit([INITIAL],1,1,0)['strategy_average_cost_usd'],'276.730000')
    def test_buy(self):
        r=project_history([INITIAL,row('2','20261111','매수',1,1,'280')],['2'])
        self.assertEqual((r['strategy_qqqm_shares'],r['strategy_average_cost_usd']),(2,'278.365000'))
    def test_sell(self):
        rows=[INITIAL,row('2','20261111','매수',1,1,'280'),row('3','20261112','매도',1,1,'310')]
        self.assertEqual(project_history(rows,['2','3'])['strategy_average_cost_usd'],'278.365000')
    def test_full_exit(self):
        self.assertEqual(project_history([INITIAL,row('3','20261112','매도',1,1,'310')],['3'])['strategy_qqqm_shares'],0)
    def test_unattributed(self):
        with self.assertRaises(RecoveryBlocked):project_history([INITIAL,row('2','20261111','매수',1,1,'280')])
    def test_partial(self):
        with self.assertRaises(RecoveryBlocked):project_history([INITIAL,row('2','20261111','매수',2,1,'280',1)],['2'])
    def test_duplicate(self):
        with self.assertRaises(RecoveryBlocked):project_history([INITIAL,INITIAL])
    def test_oversell(self):
        with self.assertRaises(RecoveryBlocked):project_history([INITIAL,row('3','20261112','매도',2,2,'310')],['3'])
    def test_balance_mismatch(self):
        with self.assertRaises(RecoveryBlocked):audit([INITIAL],2,1,0)
    def test_journal_nonempty(self):
        with self.assertRaises(RecoveryBlocked):audit([INITIAL],1,1,1)
    def test_bad_price(self):
        with self.assertRaises(RecoveryBlocked):project_history([INITIAL,row('2','20261111','매수',1,1,'NaN')],['2'])
    def test_zero_filled_cancel(self):
        r=project_history([INITIAL,row('2','20261111','매수',1,0,'0',0,1)],['2'])
        self.assertEqual(r['strategy_qqqm_shares'],1)
if __name__=='__main__':unittest.main()
