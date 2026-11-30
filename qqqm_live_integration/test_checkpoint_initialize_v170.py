import unittest
from pathlib import Path
from unittest.mock import patch
from test_prebootstrap_verify_v168 import TestV168
from checkpoint_initialize_v170 import initialize, CONFIRM
from durable_checkpoint_v161 import read_checkpoint

class V170Tests(TestV168):
    def test_requires_confirmation(self):
        r=initialize(self.base,self.backup,'NO')
        self.assertFalse(r['real_checkpoint_written'])
        self.assertFalse((self.base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3').exists())
    def test_create_then_duplicate_blocked(self):
        first=initialize(self.base,self.backup,CONFIRM)
        self.assertEqual(first['status'],'V170_REAL_INITIAL_CHECKPOINT_CREATED_VERIFIED',first)
        cp=self.base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
        self.assertEqual(read_checkpoint(cp,'000042873')['filled_qty'],1)
        second=initialize(self.base,self.backup,CONFIRM)
        self.assertFalse(second['real_checkpoint_written'])
        self.assertEqual(read_checkpoint(cp,'000042873')['filled_qty'],1)
        self.assertEqual(first['broker_orders_sent'],0)
    def test_tampered_source_blocks(self):
        import sqlite3
        with sqlite3.connect(self.ledger) as c:c.execute("UPDATE initial_position SET shares='2'")
        r=initialize(self.base,self.backup,CONFIRM)
        self.assertTrue(r['blocking_reasons'])
        self.assertFalse(r['real_checkpoint_written'])
    def test_link_collision_never_overwrites(self):
        import os
        original=os.link
        cp=self.base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
        def collide(src,dst):
            cp.write_bytes(b'other')
            return original(src,dst)
        with patch('checkpoint_initialize_v170.os.link',side_effect=collide):
            r=initialize(self.base,self.backup,CONFIRM)
        self.assertTrue(r['blocking_reasons'])
        self.assertEqual(cp.read_bytes(),b'other')
        self.assertFalse(r['real_checkpoint_written'])
if __name__=='__main__':unittest.main()
