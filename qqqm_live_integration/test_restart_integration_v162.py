import os,sqlite3,tempfile,unittest
from pathlib import Path
from restart_integration_v162 import audit,IntegrationBlocked
from durable_checkpoint_v161 import apply_snapshots

def order(no='000042873',date='20261105',qty='1',filled='1',price='276.73'):
    return {'stk_cd':'QQQM','ord_dt':date,'ord_no':no,'ord_qty':qty,'cntr_qty':filled,'cntr_uv':price}

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.j=os.path.join(self.tmp.name,'journal.sqlite3'); self.cp=os.path.join(self.tmp.name,'checkpoint.sqlite3')
        with sqlite3.connect(self.j) as c:
            c.execute('CREATE TABLE intents (intent_key TEXT, strategy_id TEXT, symbol TEXT, trading_day TEXT, side TEXT, qty INTEGER, filled_qty INTEGER, broker_order_no TEXT, state TEXT)')
    def add(self, no='TEST01',state='FILLED',qty=2,filled=2):
        with sqlite3.connect(self.j) as c:
            c.execute('INSERT INTO intents VALUES (?,?,?,?,?,?,?,?,?)',(no,'qqqm_ab_01','QQQM','20261110','BUY',qty,filled,no,state))
    def history(self,**kw): return [order(),order('TEST01','20261110','2',str(kw.get('filled',2)),'100')]
    def checkpoint(self,filled=2):
        apply_snapshots(self.cp,[{'ord_no':'TEST01','stk_cd':'QQQM','slby_tp_nm':'매수','cntr_qty':str(filled),'cntr_uv':'100'}],order_no='TEST01',order_qty=2,expected_version=-1)
    def test_initial_only_readonly(self):
        a=audit(self.j,None,[order()]);self.assertEqual(a['issue_count'],0);self.assertFalse(a['safe_to_enable_live_orders']);self.assertFalse(os.path.exists(self.cp))
    def test_missing_checkpoint_fails_certification(self):
        self.add();a=audit(self.j,None,self.history());self.assertIn('CHECKPOINT_PATH_NOT_CONFIGURED:TEST01',a['issues'])
    def test_restart_checkpoint_matches(self):
        self.add();self.checkpoint();a=audit(self.j,self.cp,self.history());self.assertEqual(a['checkpoint_matched_order_count'],1);self.assertEqual(a['issue_count'],0);self.assertFalse(a['real_restart_recovery_verified'])
    def test_duplicate_restart_readonly(self):
        self.add();self.checkpoint();a=audit(self.j,self.cp,self.history());b=audit(self.j,self.cp,self.history());self.assertEqual(a,b)
    def test_checkpoint_mismatch(self):
        self.add();self.checkpoint(1);a=audit(self.j,self.cp,self.history());self.assertTrue(any('MISMATCH' in x for x in a['issues']))
    def test_missing_checkpoint(self):
        self.add();a=audit(self.j,self.cp,self.history());self.assertTrue(any('CHECKPOINT_MISSING' in x for x in a['issues']))
    def test_unknown_blocks(self):
        self.add(state='UNKNOWN');self.checkpoint();a=audit(self.j,self.cp,self.history());self.assertTrue(any('UNRESOLVED' in x for x in a['issues']))
    def test_unattributed_order(self):
        a=audit(self.j,None,self.history());self.assertEqual(a['unattributed_broker_order_count'],1)
    def test_duplicate_order_blocked(self):
        with self.assertRaisesRegex(IntegrationBlocked,'DUPLICATE'):audit(self.j,None,[order(),order()])
    def test_wrong_initial_blocked(self):
        with self.assertRaisesRegex(IntegrationBlocked,'INITIAL_FILL_MISMATCH'):audit(self.j,None,[order(price='200')])
    def test_qty_mismatch(self):
        self.add(filled=1);a=audit(self.j,None,self.history());self.assertTrue(any('QTY_MISMATCH' in x for x in a['issues']))
    def test_no_mutation(self):
        self.add();self.checkpoint();before=Path(self.cp).read_bytes();audit(self.j,self.cp,self.history());self.assertEqual(before,Path(self.cp).read_bytes())
