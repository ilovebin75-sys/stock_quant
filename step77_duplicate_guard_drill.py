#!/usr/bin/env python3
"""STEP77: local crash/duplicate protection drill. NO broker calls or order execution."""
import argparse, sqlite3, tempfile, json, os
from pathlib import Path
from datetime import datetime, timezone

SCHEMA = '''CREATE TABLE IF NOT EXISTS step77_intents (
  client_order_key TEXT PRIMARY KEY,
  strategy TEXT NOT NULL, trade_date TEXT NOT NULL,
  symbol TEXT NOT NULL, side TEXT NOT NULL CHECK(side='BUY'),
  qty INTEGER NOT NULL CHECK(qty>0), limit_price TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('RESERVED','SUBMISSION_UNKNOWN','RECONCILED_NO_ORDER','BROKER_ACCEPTED','BROKER_REJECTED','CANCELLED')),
  created_utc TEXT NOT NULL,
  UNIQUE(strategy, trade_date, symbol, side)
);'''

def connect(path):
    con=sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute('PRAGMA busy_timeout=10000')
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA synchronous=FULL')
    con.execute(SCHEMA)
    return con

def reserve(con, key, strategy, day, symbol, qty, price):
    con.execute('BEGIN IMMEDIATE')
    try:
        con.execute('INSERT INTO step77_intents VALUES (?,?,?,?,?,?,?,?,?)',
                    (key,strategy,day,symbol,'BUY',qty,price,'RESERVED',datetime.now(timezone.utc).isoformat()))
        con.execute('COMMIT')
        return True
    except sqlite3.IntegrityError:
        con.execute('ROLLBACK')
        return False
    except Exception:
        con.execute('ROLLBACK')
        raise

def mark_unknown(con, key):
    con.execute('BEGIN IMMEDIATE')
    try:
        result=con.execute("UPDATE step77_intents SET state='SUBMISSION_UNKNOWN' WHERE client_order_key=? AND state='RESERVED'", (key,))
        con.execute('COMMIT')
        return result.rowcount==1
    except Exception:
        con.execute('ROLLBACK')
        raise

def drill():
    with tempfile.TemporaryDirectory(prefix='step77_drill_') as d:
        db=os.path.join(d,'guard.sqlite3')
        a=connect(db)
        first=reserve(a,'test-key-1','TARGET_WEIGHT_FIRST','2026-11-03','TSLA',1,'404.31')
        a.close()
        b=connect(db)
        duplicate_same_key=reserve(b,'test-key-1','TARGET_WEIGHT_FIRST','2026-11-03','TSLA',1,'404.31')
        duplicate_new_key=reserve(b,'test-key-2','TARGET_WEIGHT_FIRST','2026-11-03','TSLA',1,'404.31')
        unknown=mark_unknown(b,'test-key-1')
        b.close()
        c=connect(db)
        state=c.execute('SELECT state FROM step77_intents WHERE client_order_key=?',('test-key-1',)).fetchone()[0]
        duplicate_after_restart=reserve(c,'test-key-3','TARGET_WEIGHT_FIRST','2026-11-03','TSLA',1,'404.31')
        c.close()
        ok=first and not duplicate_same_key and not duplicate_new_key and unknown and state=='SUBMISSION_UNKNOWN' and not duplicate_after_restart
        print(json.dumps({'step':'STEP77','local_drill':'PASS' if ok else 'FAIL','first_reservation':first,
            'same_key_duplicate_blocked':not duplicate_same_key,'new_key_same_strategy_day_symbol_blocked':not duplicate_new_key,
            'unknown_state_persisted_across_restart':state=='SUBMISSION_UNKNOWN',
            'retry_after_unknown_blocked':not duplicate_after_restart,
            'broker_integration':'NOT_VERIFIED','actual_fees':'NOT_VERIFIED',
            'historical_reconciliation':'NOT_VERIFIED','explicit_approval':'MISSING',
            'real_order_execution':'BLOCKED','broker_api_calls':0},ensure_ascii=False,indent=2))
        return 0 if ok else 1

def status(path):
    if not path.exists():
        print('STEP77 database does not exist. Run init first.'); return 1
    con=connect(path)
    rows=con.execute('SELECT state,COUNT(*) FROM step77_intents GROUP BY state').fetchall()
    con.close()
    print(json.dumps({'step':'STEP77','database':str(path),'state_counts':dict(rows),
       'broker_integration':'NOT_VERIFIED','real_order_execution':'BLOCKED'},indent=2))
    return 0

def main():
    p=argparse.ArgumentParser(description='STEP77 LOCAL ONLY duplicate guard drill; never sends broker orders')
    p.add_argument('command',choices=['init','self-test','status'])
    p.add_argument('--db',default='step23_kiwoom_results/approval_orders.sqlite3')
    args=p.parse_args()
    if args.command=='self-test': return drill()
    path=Path(args.db)
    if args.command=='init':
        path.parent.mkdir(parents=True,exist_ok=True)
        con=connect(path); con.close()
        print(f'STEP77: local guard table initialized in {path}; no broker calls; orders BLOCKED')
        return 0
    return status(path)

if __name__=='__main__': raise SystemExit(main())
