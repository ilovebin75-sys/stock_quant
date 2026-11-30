import unittest
from unittest.mock import patch
from bootstrap_rehearsal_v164 import audit, RehearsalBlocked


def inputs():
    return ({'status':'V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED',
             'order_no':'000042873','side':'BUY','order_qty':1,
             'checkpoint_filled_qty':1,'checkpoint_notional_usd':'276.7300'},
            {'journal':{'sqlite_integrity_ok':True,'required_schema_present':True,'row_count':0},
             'checkpoint':{'file_exists':False,'reason':'FILE_MISSING_NO_BOOTSTRAP'},
             'initial_order_checkpoint_present':False})

class RehearsalTests(unittest.TestCase):
    def test_success(self):
        a,b=inputs(); r=audit(a,b)
        self.assertTrue(r['temporary_database_cleaned'])
        self.assertTrue(r['isolated_restart_duplicate_noop_verified'])
        self.assertTrue(r['isolated_conflict_rollback_verified'])
        self.assertFalse(r['safe_to_enable_live_orders'])
        self.assertFalse(r['real_checkpoint_written'])
    def test_unverified_status(self):
        a,b=inputs(); a['status']='UNKNOWN'
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_wrong_order(self):
        a,b=inputs(); a['order_no']='OTHER'
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_wrong_price(self):
        a,b=inputs(); a['checkpoint_notional_usd']='276.74'
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_nan_price(self):
        a,b=inputs(); a['checkpoint_notional_usd']='NaN'
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_noninteger_qty(self):
        a,b=inputs(); a['checkpoint_filled_qty']=True
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_journal_corrupt(self):
        a,b=inputs(); b['journal']['sqlite_integrity_ok']=False
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_journal_nonempty(self):
        a,b=inputs(); b['journal']['row_count']=1
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_real_checkpoint_present(self):
        a,b=inputs(); b['checkpoint']['file_exists']=True
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_unexpected_missing_reason(self):
        a,b=inputs(); b['checkpoint']['reason']='READ_ONLY_INSPECTION_FAILED'
        with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_replay_failure_fails_closed(self):
        a,b=inputs()
        with patch('bootstrap_rehearsal_v164.apply_snapshots',side_effect=OSError('failure')):
            with self.assertRaises(RehearsalBlocked): audit(a,b)
    def test_checkpoint_present_marker(self):
        a,b=inputs(); b['initial_order_checkpoint_present']=True
        with self.assertRaises(RehearsalBlocked): audit(a,b)
