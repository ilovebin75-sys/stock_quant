import unittest
from copy import deepcopy
from bootstrap_preflight_v165 import audit


def fixtures():
    current = dict(broker_qqqm_shares=1, strategy_qqqm_shares=1, broker_qqqm_available_shares=1, order_journal_row_count=0, initial_order_marker_present=True)
    history = dict(status='BROKER_QQQM_HISTORY_MATCHED_INITIAL_LEDGER', qqqm_orders=1, unaccounted_orders=0)
    cumulative = dict(status='V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED',order_no='000042873',side='BUY',order_qty=1,checkpoint_filled_qty=1,checkpoint_notional_usd='276.7300')
    journal = dict(status='V158_READ_ONLY_JOURNAL_BROKER_AUDIT',initial_order_verified=True,intent_count=0,unresolved_issue_count=0)
    diagnostics = dict(journal=dict(file_exists=True,regular_file=True,sqlite_integrity_ok=True,required_schema_present=True,read_only=True,row_count=0),checkpoint=dict(file_exists=False,reason='FILE_MISSING_NO_BOOTSTRAP'),initial_order_checkpoint_present=False)
    rehearsal = dict(status='V164_DISPOSABLE_INITIAL_BOOTSTRAP_RESTART_REHEARSAL_PASSED',isolated_sqlite_bootstrap_verified=True,isolated_restart_duplicate_noop_verified=True,isolated_conflict_rollback_verified=True,temporary_database_cleaned=True,real_checkpoint_written=False)
    return [current, history, cumulative, journal, diagnostics, rehearsal]

class PreflightTests(unittest.TestCase):
    def test_clean(self):
        r=audit(*fixtures());self.assertTrue(r['preflight_conditions_passed']);self.assertFalse(r['safe_to_enable_live_orders'])
    def test_each_guard(self):
        mutations=[(0,'broker_qqqm_shares',2),(0,'order_journal_row_count',1),(1,'unaccounted_orders',1),(2,'checkpoint_notional_usd','277.00'),(2,'order_no','X'),(3,'unresolved_issue_count',1),(4,'initial_order_checkpoint_present',True),(5,'temporary_database_cleaned',False)]
        for idx,key,val in mutations:
            with self.subTest(key=key):
                args=deepcopy(fixtures());args[idx][key]=val
                r=audit(*args);self.assertFalse(r['preflight_conditions_passed']);self.assertTrue(r['blocking_reasons'])
    def test_missing_checkpoint_state(self):
        args=fixtures();args[4]['checkpoint']['file_exists']=True
        self.assertFalse(audit(*args)['preflight_conditions_passed'])
    def test_invalid_notional(self):
        for value in ('NaN','Infinity','oops',None):
            args=fixtures();args[2]['checkpoint_notional_usd']=value
            self.assertFalse(audit(*args)['preflight_conditions_passed'])
    def test_no_input_mutation(self):
        args=fixtures();before=deepcopy(args);audit(*args);self.assertEqual(args,before)

if __name__=='__main__': unittest.main()
