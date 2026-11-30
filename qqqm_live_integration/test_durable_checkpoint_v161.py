import os, tempfile, unittest
from durable_checkpoint_v161 import apply_snapshots,read_checkpoint,CheckpointBlocked,audit_initial

def snap(q,avg,order='TEST001',side='매수'):
    return {'ord_no':order,'stk_cd':'QQQM','slby_tp_nm':side,'cntr_qty':str(q),'cntr_uv':str(avg)}

class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=os.path.join(self.tmp.name,'state.sqlite3')
    def tearDown(self):self.tmp.cleanup()
    def apply(self,rows,**kwargs):
        return apply_snapshots(self.db,rows,order_no='TEST001',order_qty=3,**kwargs)
    def test_initial_and_restart(self):
        a=self.apply([snap(1,'100')],expected_version=-1)
        self.assertEqual((a['version'],a['filled_qty']),(0,1))
        self.assertEqual(read_checkpoint(self.db,'TEST001')['filled_qty'],1)
        b=self.apply([snap(2,'101')],expected_version=0)
        self.assertEqual((b['new_deltas'][0]['delta_qty'],b['version']),(1,1))
        self.assertEqual(b['new_deltas'][0]['delta_notional_usd'],'102')
    def test_duplicate_idempotent(self):
        self.apply([snap(1,'100')],expected_version=-1)
        r=self.apply([snap(1,'100')],expected_version=0)
        self.assertEqual(r['status'],'UNCHANGED_DUPLICATE_SNAPSHOT')
        self.assertEqual(read_checkpoint(self.db,'TEST001')['version'],0)
    def test_stale_version_rejected(self):
        self.apply([snap(1,'100')],expected_version=-1)
        with self.assertRaisesRegex(CheckpointBlocked,'STALE'):self.apply([snap(2,'101')],expected_version=-1)
    def test_missing_cannot_reset(self):
        with self.assertRaisesRegex(CheckpointBlocked,'MISSING'):self.apply([snap(1,'100')],expected_version=0)
    def test_failure_rollback_update(self):
        self.apply([snap(1,'100')],expected_version=-1)
        with self.assertRaisesRegex(CheckpointBlocked,'INJECTED'):self.apply([snap(2,'101')],expected_version=0,inject_failure=True)
        self.assertEqual(read_checkpoint(self.db,'TEST001')['filled_qty'],1)
    def test_failure_rollback_insert(self):
        with self.assertRaisesRegex(CheckpointBlocked,'INJECTED'):self.apply([snap(1,'100')],expected_version=-1,inject_failure=True)
        with self.assertRaisesRegex(CheckpointBlocked,'MISSING'):read_checkpoint(self.db,'TEST001')
    def test_identity_conflict(self):
        self.apply([snap(1,'100')],expected_version=-1)
        with self.assertRaisesRegex(CheckpointBlocked,'IDENTITY'):apply_snapshots(self.db,[snap(2,'100',side='매도')],order_no='TEST001',order_qty=3,side='SELL',expected_version=0)
    def test_regression_blocked(self):
        self.apply([snap(2,'100')],expected_version=-1)
        with self.assertRaisesRegex(CheckpointBlocked,'DECREASING'):self.apply([snap(1,'100')],expected_version=0)
    def test_notional_conflict_blocked(self):
        self.apply([snap(1,'100')],expected_version=-1)
        with self.assertRaisesRegex(CheckpointBlocked,'CONFLICTING'):self.apply([snap(1,'101')],expected_version=0)
    def test_overfill_blocked(self):
        with self.assertRaisesRegex(CheckpointBlocked,'OVERFILL'):self.apply([snap(4,'100')],expected_version=-1)
    def test_no_prior_database_read(self):
        with self.assertRaisesRegex(CheckpointBlocked,'MISSING'):read_checkpoint(self.db,'TEST001')
    def test_audit_readonly(self):
        r=audit_initial({'checkpoint_filled_qty':1,'checkpoint_notional_usd':'276.7300'})
        self.assertFalse(r['checkpoint_database_written_by_live_check'])
        self.assertFalse(os.path.exists(self.db))
    def test_second_order_isolated(self):
        self.apply([snap(1,'100')],expected_version=-1)
        apply_snapshots(self.db,[snap(1,'200',order='TEST002')],order_no='TEST002',order_qty=2,expected_version=-1)
        self.assertEqual(read_checkpoint(self.db,'TEST001')['filled_qty'],1)
        self.assertEqual(read_checkpoint(self.db,'TEST002')['filled_qty'],1)
    def test_full_fill(self):
        self.apply([snap(1,'100')],expected_version=-1)
        r=self.apply([snap(3,'102')],expected_version=0)
        self.assertEqual(r['new_deltas'][0]['delta_qty'],2)
        self.assertEqual(read_checkpoint(self.db,'TEST001')['filled_qty'],3)
