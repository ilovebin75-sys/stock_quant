#!/usr/bin/env python3
"""QQQM broker submission engine. Real order path exists but fails closed until
an independently verified live safety gate has been implemented and enabled.
Never use this module as a substitute for live quotes/fill reconciliation.
"""
import argparse
import datetime as dt
import json
import sqlite3
import subprocess
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'qqqm_state'
DB = STATE / 'cycle_ledger.sqlite3'
CONTROL = STATE / 'qqqm_control.json'
NY = ZoneInfo('America/New_York')


def blocked(msg):
    raise SystemExit('BLOCKED: ' + msg)


def read_only():
    if not DB.is_file() or not CONTROL.is_file():
        blocked('missing live ledger/control')
    with sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True) as con:
        meta = dict(con.execute('SELECT key,value FROM meta'))
        pending = con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status NOT IN ('FILLED','CANCELLED','REJECTED')").fetchone()[0]
    control = json.loads(CONTROL.read_text(encoding='utf-8'))
    return meta, control, pending


def ensure_schema(con):
    cols = {r[1] for r in con.execute('PRAGMA table_info(live_order_intents)')}
    needed = {'intent_id','symbol','trade_date','cycle_number','bucket','side','qty','status','broker_order_ref','created_utc','updated_utc'}
    if not needed <= cols:
        blocked('unexpected live_order_intents schema')
    con.execute('CREATE UNIQUE INDEX IF NOT EXISTS qqqm_intent_once_per_bucket ON live_order_intents(trade_date,cycle_number,bucket,side)')


def reserve(day, cycle, bucket):
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    with sqlite3.connect(DB, timeout=15, isolation_level=None) as con:
        con.execute('BEGIN IMMEDIATE')
        try:
            ensure_schema(con)
            meta = dict(con.execute('SELECT key,value FROM meta'))
            if meta.get('cycle_number') != str(cycle) or meta.get('cycle_day') in ('0',None):
                blocked('cycle changed or DAY1 not started')
            intent = str(uuid.uuid4())
            con.execute('''INSERT INTO live_order_intents
                (intent_id,symbol,trade_date,cycle_number,bucket,side,qty,status,broker_order_ref,created_utc,updated_utc)
                VALUES (?,'QQQM',?,? ,?,'BUY',1,'SUBMITTING',NULL,?,?)''',
                (intent,day,cycle,bucket,now,now))
            con.execute('COMMIT')
            return intent
        except sqlite3.IntegrityError:
            con.execute('ROLLBACK')
            blocked('duplicate intent; broker reconciliation required')
        except BaseException:
            if con.in_transaction:
                con.execute('ROLLBACK')
            raise


def mark(intent, status, order_ref=None):
    with sqlite3.connect(DB, timeout=15) as con:
        con.execute('''UPDATE live_order_intents SET status=?,broker_order_ref=?,updated_utc=?
                       WHERE intent_id=? AND status='SUBMITTING' ''',
                    (status,order_ref,dt.datetime.now(dt.timezone.utc).isoformat(),intent))


def submit(bucket, price):
    cmd = ['kiwoomcli','overseas','orders','buy','--exchange','NASDAQ','--code','QQQM',
           '--qty','1','--order-type', 'loc' if bucket == 'A' else 'limit',
           '--price',str(price),'--profile','quant_bin','--format','json','--confirm']
    # Caller MUST reserve a SUBMITTING intent before this call. A timeout is UNKNOWN,
    # not a failed order: the broker may have accepted the request.
    return subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bucket',choices=['A','B'],required=True)
    p.add_argument('--price',required=True)
    p.add_argument('--execute',action='store_true',help='request live execution; safety gate still required')
    a = p.parse_args()
    try:
        price = Decimal(a.price)
    except InvalidOperation:
        blocked('invalid price')
    if not price.is_finite() or price <= 0 or price.as_tuple().exponent < -4:
        blocked('invalid USD price precision')
    meta, control, pending = read_only()
    now = dt.datetime.now(NY)
    if meta.get('symbol')!='QQQM' or meta.get('profile')!='quant_bin':
        blocked('strategy identity mismatch')
    print('STEP113 | QQQM',a.bucket,'BUY 1', 'LOC' if a.bucket=='A' else 'LIMIT',str(price))
    print('NY TIME:',now.isoformat())
    print('CONTROL:',control.get('mode'),'| EXECUTION:',meta.get('execution'))
    print('UNRESOLVED INTENTS:',pending)
    if not a.execute:
        print('PREVIEW ONLY | broker orders: 0 | ledger writes: 0')
        return
    if control.get('mode')!='LIVE_APPROVED' or meta.get('execution')!='APPROVED':
        blocked('account STOPPED; independent execution approval required')
    if pending or meta.get('pending_reconciliation')!='NO':
        blocked('unresolved orders/fill reconciliation')
    # No trustworthy quote freshness, orderable quantity, open-order and broker
    # fill evidence are provided by this module. Do not silently bypass them.
    blocked('real-time quote, broker buying power, open orders, fill reconciliation and LOC cutoff gates not yet integrated')
    # Once an independently audited controller verifies all gates, it can use
    # reserve() -> submit() -> mark() with broker-specific response validation.
    # Never blindly retry SUBMITTING or UNKNOWN. Never infer a fill from an ACK.

if __name__=='__main__':
    main()
