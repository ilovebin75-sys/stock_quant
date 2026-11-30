import sqlite3, tempfile, unittest
from pathlib import Path
from order_transport_audit_v171 import audit

class V171Tests(unittest.TestCase):
 def test_missing_checkpoint_blocks(self):
  with tempfile.TemporaryDirectory() as t:
   r=audit(t,cli='/bin/echo')
   self.assertFalse(r['checkpoint_verified']);self.assertFalse(r['safe_to_enable_live_orders'])
 def test_valid_checkpoint_read_only(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3';p.parent.mkdir(parents=True)
   with sqlite3.connect(p) as c:
    c.execute('CREATE TABLE cumulative_checkpoint_v161(order_no TEXT,symbol TEXT,side TEXT,order_qty INTEGER,filled_qty INTEGER,notional_usd TEXT,version INTEGER)')
    c.execute('INSERT INTO cumulative_checkpoint_v161 VALUES(?,?,?,?,?,?,?)',('000042873','QQQM','BUY',1,1,'276.73',0))
   r=audit(t,cli='/bin/echo');self.assertTrue(r['checkpoint_verified']);self.assertFalse(r['live_orders_enabled']);self.assertEqual(r['broker_orders_sent'],0)
 def test_wrong_notional_blocks(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3';p.parent.mkdir(parents=True)
   with sqlite3.connect(p) as c:
    c.execute('CREATE TABLE cumulative_checkpoint_v161(order_no TEXT,symbol TEXT,side TEXT,order_qty INTEGER,filled_qty INTEGER,notional_usd TEXT,version INTEGER)')
    c.execute('INSERT INTO cumulative_checkpoint_v161 VALUES(?,?,?,?,?,?,?)',('000042873','QQQM','BUY',1,1,'999',0))
   self.assertFalse(audit(t,cli='/bin/echo')['checkpoint_verified'])
if __name__=='__main__':unittest.main()
