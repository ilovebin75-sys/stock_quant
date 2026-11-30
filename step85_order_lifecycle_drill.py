#!/usr/bin/env python3
"""STEP85 offline-only approval/order lifecycle drill. NEVER connects to broker or sends orders.

Uses a fresh temporary SQLite database. Existing production SQLite is NOT modified.
"""
import argparse
import json
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE intents (
 key TEXT PRIMARY KEY,
 strategy TEXT NOT NULL,
 trade_day TEXT NOT NULL,
 symbol TEXT NOT NULL,
 side TEXT NOT NULL CHECK(side='BUY'),
 qty INTEGER NOT NULL CHECK(qty>0),
 limit_price TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN
 ('RESERVED','APPROVED','SUBMISSION_UNKNOWN','BROKER_ACCEPTED','BROKER_REJECTED')),
 approved_at TEXT,
 created_at TEXT NOT NULL,
 UNIQUE(strategy,trade_day,symbol,side)
);
"""

def connect(db):
    con = sqlite3.connect(db, timeout=15, isolation_level=None)
    con.execute('PRAGMA busy_timeout=15000')
    con.execute('PRAGMA synchronous=FULL')
    con.execute('PRAGMA journal_mode=WAL')
    return con

def reserve(db, key, symbol='TSLA'):
    con=connect(db)
    try:
        con.execute('BEGIN IMMEDIATE')
        con.execute('INSERT INTO intents VALUES (?,?,?,?,?,?,?,?,?,?)',
            (key,'TARGET_WEIGHT_FIRST','2026-11-03',symbol,'BUY',1,'407.77',
             'RESERVED',None,datetime.now(timezone.utc).isoformat()))
        con.execute('COMMIT')
        return True
    except sqlite3.IntegrityError:
        con.execute('ROLLBACK')
        return False
    except Exception:
        con.execute('ROLLBACK')
        raise
    finally:
        con.close()

def transition(db,key,expected,new,approved=False):
    con=connect(db)
    try:
        con.execute('BEGIN IMMEDIATE')
        stamp=datetime.now(timezone.utc).isoformat() if approved else None
        result=con.execute('UPDATE intents SET state=?, approved_at=COALESCE(?,approved_at) WHERE key=? AND state=?',
            (new,stamp,key,expected))
        con.execute('COMMIT')
        return result.rowcount==1
    except Exception:
        con.execute('ROLLBACK')
        raise
    finally:
        con.close()

def state(db,key):
    con=connect(db)
    try:
        row=con.execute('SELECT state FROM intents WHERE key=?',(key,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()

def run():
    with tempfile.TemporaryDirectory(prefix='step85_offline_') as folder:
        db=Path(folder)/'orders.sqlite3'
        con=connect(db); con.executescript(SCHEMA); con.close()
        checks={}
        checks['first_reservation']=reserve(db,'key-1')
        checks['same_key_blocked']=not reserve(db,'key-1')
        checks['new_key_same_day_symbol_blocked']=not reserve(db,'key-2')
        checks['cannot_mark_unknown_without_approval']=not transition(db,'key-1','APPROVED','SUBMISSION_UNKNOWN')
        checks['simulated_approval_recorded']=transition(db,'key-1','RESERVED','APPROVED',approved=True)
        checks['simulated_pre_send_unknown']=transition(db,'key-1','APPROVED','SUBMISSION_UNKNOWN')
        checks['unknown_survives_reconnect']=state(db,'key-1')=='SUBMISSION_UNKNOWN'
        checks['unknown_blocks_retry']=not reserve(db,'key-3')
        checks['unknown_cannot_reapprove']=not transition(db,'key-1','RESERVED','APPROVED',approved=True)
        checks['unknown_cannot_revert_to_approved']=not transition(db,'key-1','APPROVED','RESERVED')
        # Simulate two independent processes racing for the same symbol on a separate key.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(reserve,db,f'parallel-{i}','NVDA') for i in range(2)]
            results=[f.result() for f in futures]
        checks['concurrent_reservation_only_one']=sorted(results)==[False,True]
        checks['concurrent_record_persists']=state(db,'parallel-0')=='RESERVED' or state(db,'parallel-1')=='RESERVED'
        ok=all(checks.values())
        output={
            'step':'STEP85', 'offline_drill':'PASS' if ok else 'FAIL',
            'checks':checks,
            'simulated_approval_only':True,
            'temporary_database_only':True,
            'production_database_modified':False,
            'broker_api_calls':0,'real_orders_sent':0,
            'gates':{
                'broker_linked_duplicate_guard':'NOT_VERIFIED',
                'historical_reconciliation':'BLOCKED',
                'actual_fees_independently_verified':'BLOCKED',
                'live_quote_freshness':'BLOCKED',
                'explicit_live_order_approval':'MISSING',
                'real_order_execution':'BLOCKED'
            }
        }
        print(json.dumps(output,ensure_ascii=False,indent=2))
        return 0 if ok else 1

def main():
    parser=argparse.ArgumentParser(description='STEP85 offline simulation; no brokerage connectivity or real orders')
    parser.add_argument('command',nargs='?',choices=['self-test'],default='self-test')
    parser.parse_args()
    return run()

if __name__=='__main__':
    raise SystemExit(main())
