import unittest
from execution_audit_v159 import audit, ExecutionAuditBlocked

ROW={'ord_no':'000042873','stk_cd':'QQQM','slby_tp_nm':'매수','cntr_qty':'1','cntr_uv':'276.73'}

class Tests(unittest.TestCase):
    def test_initial(self):
        result=audit({'return_code':0,'result_list':[ROW]},[ROW]);self.assertFalse(result['safe_to_enable_live_orders']);self.assertFalse(result['partial_fill_replay_verified'])
    def test_duplicate(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':0,'result_list':[ROW,ROW]},[ROW])
    def test_quantity(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':0,'result_list':[dict(ROW,cntr_qty='2')]},[ROW])
    def test_price(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':0,'result_list':[dict(ROW,cntr_uv='270')]},[ROW])
    def test_broker_mismatch(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':0,'result_list':[ROW]},[dict(ROW,cntr_qty='0')])
    def test_unverified(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':-1,'result_list':[ROW]},[ROW])
    def test_invalid_negative(self):
        with self.assertRaises(ExecutionAuditBlocked):audit({'return_code':0,'result_list':[dict(ROW,cntr_qty='-1')]},[ROW])
