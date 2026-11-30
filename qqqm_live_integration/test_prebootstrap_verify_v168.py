import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from prebootstrap_verify_v168 import audit

class TestV168(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.base=Path(self.tmp.name)
        self.ledger=self.base/'quant_common_v55/state/qqqm_strategy.sqlite3'
        self.journal=self.base/'qqqm_live_integration/state/qqqm_intents_v144.sqlite3'
        self.ledger.parent.mkdir(parents=True); self.journal.parent.mkdir(parents=True)
        with sqlite3.connect(self.ledger) as c:
            c.execute('CREATE TABLE initial_position(strategy_id TEXT,symbol TEXT,shares TEXT,average_cost_usd TEXT,source_order_no TEXT)')
            c.execute('INSERT INTO initial_position VALUES (?,?,?,?,?)',('qqqm_ab_01','QQQM','1','276.73','000042873'))
            c.execute('CREATE TABLE order_journal_v56(intent_id TEXT,state TEXT)')
        with sqlite3.connect(self.journal) as c:
            c.execute('CREATE TABLE intents(intent_key TEXT,strategy_id TEXT,symbol TEXT,side TEXT,qty INTEGER,state TEXT,broker_order_no TEXT,filled_qty INTEGER)')
        self.backup=self.base/'qqqm_live_integration/backups/pre_bootstrap_v167_test'
        self.backup.mkdir(parents=True)
        entries={}
        for name,src in [('ledger',self.ledger),('journal',self.journal)]:
            dest=self.backup/(name+'.sqlite3'); dest.write_bytes(src.read_bytes())
            entries[name]={'path':str(dest),'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'isolated_restore_verified':True}
        (self.backup/'backup_report_v167.json').write_text(json.dumps({'status':'V167_ONLINE_BACKUP_AND_ISOLATED_RESTORE_VERIFIED','restore_tests_passed':True,'backup_dir':str(self.backup),'backup_files':entries}))
    def tearDown(self):self.tmp.cleanup()
    def test_valid(self):
        r=audit(self.base,self.backup);self.assertTrue(r['backup_verified'],r)
        self.assertFalse(r['safe_to_enable_live_orders'])
    def test_tampered_backup(self):
        (self.backup/'journal.sqlite3').write_bytes(b'bad')
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
    def test_checkpoint_exists(self):
        (self.base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3').touch()
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
    def test_source_changed(self):
        with sqlite3.connect(self.ledger) as c:c.execute("UPDATE initial_position SET shares='2'")
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
    def test_missing_report(self):
        (self.backup/'backup_report_v167.json').unlink()
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
    def test_symlink_backup(self):
        p=self.backup/'ledger.sqlite3';p.unlink();p.symlink_to(self.ledger)
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
    def test_nonempty_journal(self):
        with sqlite3.connect(self.journal) as c:c.execute("INSERT INTO intents(intent_key) VALUES ('x')")
        self.assertFalse(audit(self.base,self.backup)['backup_verified'])
if __name__=='__main__':unittest.main()
