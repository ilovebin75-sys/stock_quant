import unittest, tempfile, sqlite3
from pathlib import Path
from checkpoint_diagnostics_v163 import audit

class TestV163(unittest.TestCase):
    def test_missing_does_not_create(self):
        with tempfile.TemporaryDirectory() as d:
            j=Path(d)/'journal.sqlite3'; c=Path(d)/'checkpoint.sqlite3'
            result=audit(j,c)
            self.assertFalse(j.exists()); self.assertFalse(c.exists())
            self.assertFalse(result['safe_to_enable_live_orders'])
            self.assertEqual(result['checkpoint']['reason'],'FILE_MISSING_NO_BOOTSTRAP')
    def test_valid_schemas(self):
        with tempfile.TemporaryDirectory() as d:
            j=Path(d)/'journal.sqlite3'; c=Path(d)/'checkpoint.sqlite3'
            with sqlite3.connect(j) as con:
                con.execute('CREATE TABLE intents(intent_key TEXT,strategy_id TEXT,symbol TEXT,side TEXT,qty INT,state TEXT,broker_order_no TEXT,filled_qty INT)')
            with sqlite3.connect(c) as con:
                con.execute('CREATE TABLE cumulative_checkpoint_v161(order_no TEXT,symbol TEXT,side TEXT,order_qty INT,filled_qty INT,notional_usd TEXT,version INT)')
                con.execute("INSERT INTO cumulative_checkpoint_v161 VALUES('000042873','QQQM','BUY',1,1,'276.73',0)")
            result=audit(j,c)
            self.assertTrue(result['journal']['required_schema_present'])
            self.assertTrue(result['checkpoint']['sqlite_integrity_ok'])
            self.assertTrue(result['initial_order_checkpoint_present'])
            self.assertFalse(result['real_restart_recovery_verified'])
    def test_invalid_schema(self):
        with tempfile.TemporaryDirectory() as d:
            c=Path(d)/'checkpoint.sqlite3'
            with sqlite3.connect(c) as con: con.execute('CREATE TABLE other(x INT)')
            result=audit(Path(d)/'missing',c)
            self.assertFalse(result['checkpoint']['required_schema_present'])
            self.assertFalse(result['safe_to_enable_live_orders'])
    def test_invalid_database(self):
        with tempfile.TemporaryDirectory() as d:
            c=Path(d)/'checkpoint.sqlite3'; c.write_text('not a database')
            result=audit(Path(d)/'missing',c)
            self.assertEqual(result['checkpoint']['reason'],'READ_ONLY_INSPECTION_FAILED')
    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'real'; target.write_text('x')
            link=Path(d)/'link'; link.symlink_to(target)
            result=audit(Path(d)/'missing',link)
            self.assertEqual(result['checkpoint']['reason'],'UNSAFE_FILE_TYPE')
if __name__=='__main__': unittest.main()
