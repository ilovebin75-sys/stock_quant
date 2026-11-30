import sqlite3
import tempfile
import unittest
from pathlib import Path
from order_journal_v144 import initialize, reserve
from journal_recovery_v158 import audit, RecoveryBlocked

INITIAL = {'stk_cd':'QQQM','ord_dt':'20261105','ord_no':'000042873','ord_qty':'1','cntr_qty':'1'}

class JournalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name)/'journal.sqlite3'
        initialize(self.db)
    def test_initial_only(self):
        r=audit(self.db,[INITIAL])
        self.assertEqual(r['unresolved_issue_count'],0)
        self.assertFalse(r['safe_to_enable_live_orders'])
    def test_unattributed_order(self):
        r=audit(self.db,[INITIAL,dict(INITIAL,ord_no='999',ord_dt='20261110')])
        self.assertEqual(r['unattributed_broker_order_count'],1)
    def test_reserved_intent(self):
        reserve(self.db,trading_day='20261110',slot='A',side='BUY',qty=1)
        r=audit(self.db,[INITIAL])
        self.assertGreater(r['unresolved_issue_count'],0)
    def test_unknown_ack_no_retry(self):
        reserve(self.db,trading_day='20261110',slot='B',side='BUY',qty=1)
        with sqlite3.connect(self.db) as con:
            con.execute("UPDATE intents SET state='UNKNOWN'")
        r=audit(self.db,[INITIAL])
        self.assertFalse(r['auto_retry_unknown_allowed'])
    def test_duplicate_broker(self):
        with self.assertRaisesRegex(RecoveryBlocked,'DUPLICATE_BROKER_ORDER'):
            audit(self.db,[INITIAL,INITIAL])
    def test_missing_initial(self):
        with self.assertRaisesRegex(RecoveryBlocked,'INITIAL_ORDER_NOT_FOUND'):
            audit(self.db,[])
    def test_broker_fill_mismatch(self):
        reserve(self.db,trading_day='20261110',slot='A',side='BUY',qty=1)
        with sqlite3.connect(self.db) as con:
            con.execute("UPDATE intents SET state='FILLED',broker_order_no='123',filled_qty=1")
        extra=dict(INITIAL,ord_dt='20261110',ord_no='123',cntr_qty='0')
        r=audit(self.db,[INITIAL,extra])
        self.assertTrue(any(x.startswith('FILL_QUANTITY_MISMATCH') for x in r['issues']))
    def test_no_db_mutation(self):
        before=self.db.read_bytes()
        audit(self.db,[INITIAL])
        self.assertEqual(before,self.db.read_bytes())

if __name__=='__main__': unittest.main()
