import copy
import unittest
from cross_api_reconcile_v192 import audit,ReconcileBlocked

O={'return_code':0,'result_list':[{'ord_dt':'20261105','ord_no':'000042873','stk_cd':'QQQM','crnc_code':'USD','slby_tp_nm':'매수','ord_qty':'000000000001','cntr_qty':'000000000001','cncl_qty':'000000000000','ord_remnq':'000000000000','cntr_uv':'276.7300','ord_uv':'304.3900','ord_time':'23:43:57','comm_ord_tp_nm':'REST API','trde_tp':'시장가','cntr_amt':'276.7300'}]}
F={'return_code':0,'result_list':[{k:v for k,v in O['result_list'][0].items() if k!='ord_dt' and k!='cntr_amt' and k!='trde_tp'} | {'frgn_trde_tp':'시장가','ord_stat_nm':'체결완료'}]}
class Test(unittest.TestCase):
    def test_success(self): self.assertTrue(audit(O,F)['cross_api_consistent'])
    def test_price_mismatch(self):
        f=copy.deepcopy(F); f['result_list'][0]['cntr_uv']='276.74'
        with self.assertRaises(ReconcileBlocked): audit(O,f)
    def test_duplicate(self):
        f=copy.deepcopy(F); f['result_list'].append(f['result_list'][0])
        with self.assertRaises(ReconcileBlocked): audit(O,f)
    def test_bad_status(self):
        f=copy.deepcopy(F); f['result_list'][0]['ord_stat_nm']='접수'
        with self.assertRaises(ReconcileBlocked): audit(O,f)
    def test_api_failure(self):
        o=copy.deepcopy(O); o['return_code']=1
        with self.assertRaises(ReconcileBlocked): audit(o,F)
    def test_qty_mismatch(self):
        f=copy.deepcopy(F); f['result_list'][0]['cntr_qty']='0'
        with self.assertRaises(ReconcileBlocked): audit(O,f)
    def test_nonfinite(self):
        f=copy.deepcopy(F); f['result_list'][0]['ord_uv']='NaN'
        with self.assertRaises(ReconcileBlocked): audit(O,f)
if __name__=='__main__': unittest.main()
