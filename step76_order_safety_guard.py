#!/usr/bin/env python3
"""STEP 76: local, read-only order safety database initialization and clock audit.
NO broker calls and NO order transmission. Python standard library only.
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULT_DB = Path('step23_kiwoom_results/approval_orders.sqlite3')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS order_intents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_order_key TEXT NOT NULL UNIQUE,
  strategy_id TEXT NOT NULL,
  trading_date_ny TEXT NOT NULL,
  symbol TEXT NOT NULL CHECK(symbol IN ('TSLA','NVDA','QQQ')),
  side TEXT NOT NULL CHECK(side='BUY'),
  quantity INTEGER NOT NULL CHECK(quantity>0),
  limit_price_cents INTEGER NOT NULL CHECK(limit_price_cents>0),
  status TEXT NOT NULL CHECK(status IN
    ('DRAFT','APPROVED','SENDING','ACKNOWLEDGED','PARTIAL','FILLED',
     'CANCELLED','REJECTED','UNKNOWN_BLOCKED')),
  broker_order_id TEXT,
  created_at_utc TEXT NOT NULL,
  updated_at_utc TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_day_symbol_side
ON order_intents(strategy_id, trading_date_ny, symbol, side);
CREATE TABLE IF NOT EXISTS safety_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_at_utc TEXT NOT NULL,
  event_type TEXT NOT NULL,
  detail TEXT NOT NULL
);
'''

def connect(db):
    db.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(db.parent, 0o700) if db.parent.name == 'step23_kiwoom_results' else None
    con = sqlite3.connect(str(db), timeout=10)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA busy_timeout=10000')
    con.execute('PRAGMA synchronous=FULL')
    con.executescript(SCHEMA)
    con.commit()
    try: os.chmod(db, 0o600)
    except OSError: pass
    return con

def main():
    p=argparse.ArgumentParser(description='STEP76: order guard foundation; NO orders sent')
    p.add_argument('action',choices=['init','status','clock'])
    p.add_argument('--db',type=Path,default=DEFAULT_DB)
    a=p.parse_args()
    now=datetime.now(timezone.utc)
    ny=now.astimezone(ZoneInfo('America/New_York'))
    local=now.astimezone()
    if a.action == 'clock':
        print(json.dumps({'mac_local':local.isoformat(timespec='seconds'),
            'new_york':ny.isoformat(timespec='seconds'),
            'utc':now.isoformat(timespec='seconds'),
            'note':'Clock only. Does not validate NTP sync or market calendar.',
            'order_execution':'BLOCKED'},ensure_ascii=False,indent=2))
        return
    con=connect(a.db)
    count=con.execute('SELECT COUNT(*) FROM order_intents').fetchone()[0]
    statuses=dict(con.execute('SELECT status,COUNT(*) FROM order_intents GROUP BY status').fetchall())
    con.close()
    print('STEP76: LOCAL ORDER GUARD FOUNDATION')
    print('Database:',a.db)
    print('Stored intents:',count,'| states:',statuses)
    print('Unique keys: client_order_key; strategy/date/symbol/side')
    print('GATE durable_duplicate_guard: NOT VERIFIED (schema only; broker integration untested)')
    print('GATE actual_fees_confirmed: BLOCKED')
    print('GATE historical_reconciliation: BLOCKED')
    print('GATE explicit_order_approval: BLOCKED')
    print('ORDER EXECUTION: BLOCKED — no broker API calls, no orders sent')

if __name__=='__main__':
    main()
