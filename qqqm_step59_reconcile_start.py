#!/usr/bin/env python3
"""STEP59: verify QQQM broker holdings and reconcile local ledger; optionally arm DAY1.

No orders. DAY1 is recorded only on a verified, completed US trading session,
not by this script. 'arm' records an intended start date, without incrementing day.
"""
import argparse
import datetime as dt
import json
import sqlite3
import subprocess
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

DB=Path('qqqm_state/cycle_ledger.sqlite3')
NY=ZoneInfo('America/New_York')

def fail(message): raise SystemExit('BLOCKED: '+message)

def positive_int(value):
    try:
        d=Decimal(str(value))
        if d!=d.to_integral_value() or d<0: raise ValueError()
        return int(d)
    except (InvalidOperation, ValueError): fail('invalid broker quantity')

def query_balance():
    cmd=['kiwoomcli','overseas','accounts','balance','--pages','0',
         '--profile','quant_bin','--format','json','--named']
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=70)
    except (OSError,subprocess.TimeoutExpired): fail('broker balance unavailable')
    if p.returncode: fail('broker balance CLI error (no ledger changes)')
    try: data=json.loads(p.stdout)
    except ValueError: fail('invalid broker balance JSON')
    if not isinstance(data,dict) or str(data.get('return_code'))!='0': fail('broker balance API unsuccessful')
    rows=data.get('결과리스트')
    if not isinstance(rows,list): fail('named holdings list missing')
    matches=[r for r in rows if isinstance(r,dict) and r.get('종목코드')=='QQQM']
    if len(matches)!=1: fail('QQQM must appear exactly once')
    r=matches[0]
    if r.get('통화코드')!='USD': fail('QQQM balance currency not USD')
    held=positive_int(r.get('보유수량'))
    sellable=positive_int(r.get('매도가능수량'))
    settled=positive_int(r.get('결제기준수량'))
    prior_buy=positive_int(r.get('전일매수수량'))
    if sellable>held or settled>held: fail('inconsistent broker quantity fields')
    try: cost=Decimal(str(r['매입단가']))
    except (KeyError,InvalidOperation): fail('broker cost invalid')
    if not cost.is_finite() or cost<=0: fail('broker cost nonpositive')
    return held,sellable,settled,prior_buy,cost

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=['reconcile','arm','status'])
    ap.add_argument('--start-date',help='US market date YYYY-MM-DD for future DAY1; arm only')
    ap.add_argument('--confirm-real-read',action='store_true')
    args=ap.parse_args()
    if not DB.is_file(): fail('ledger missing')
    con=sqlite3.connect(DB,timeout=10)
    con.execute('PRAGMA busy_timeout=10000')
    try:
        m=dict(con.execute('SELECT key,value FROM meta'))
        if any(m.get(k)!=v for k,v in {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED'}.items()): fail('ledger identity/execution mismatch')
        if args.action=='status':
            print('STEP59 | STATUS | EXECUTION BLOCKED')
            print('RECONCILIATION:',m.get('pending_reconciliation'),'| DAY:',m.get('cycle_day'))
            print('ARMED DAY1:',m.get('armed_day1_date','NOT_ARMED'))
            return
        if not args.confirm_real_read: fail('--confirm-real-read required')
        held,sellable,settled,prior_buy,cost=query_balance()
        shares=positive_int(m.get('shares'))
        if shares!=held: fail(f'ledger {shares} vs broker {held} shares')
        if shares!=1 or Decimal(m.get('total_cost','0'))!=Decimal('276.7300'):
            fail('seed ledger unexpectedly changed; manual review required')
        if abs(cost-Decimal('276.73'))>Decimal('0.01'):
            fail('broker average cost differs from verified seed')
        if con.execute('SELECT COUNT(*) FROM fills WHERE fill_id=? AND side=? AND qty=?',
                       ('SEED_20261105_QQQM_1_2767300','BUY',1)).fetchone()[0]!=1:
            fail('seed fill not verified in ledger')
        if m.get('cycle_day')!='0' or m.get('cycle_start')!='NOT_STARTED':
            fail('cycle already started; do not overwrite')
        tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'live_order_intents' not in tables: fail('STEP49 journal missing')
        pending=con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status IN ('PREPARED','SUBMITTING','UNKNOWN','ACCEPTED','PARTIAL')").fetchone()[0]
        if pending: fail(f'{pending} unresolved local order intents')
        # This step confirms the position only. Open orders must be freshly rechecked
        # at actual order time; a past zero-open-orders result is not authorization.
        if args.action=='arm':
            if m.get('pending_reconciliation')!='NO': fail('run reconcile first')
            if not args.start_date: fail('--start-date required')
            try: start=dt.date.fromisoformat(args.start_date)
            except ValueError: fail('invalid --start-date')
            if start<=dt.datetime.now(NY).date(): fail('DAY1 arm date must be in the future in New York')
            if start.weekday()>=5: fail('DAY1 cannot be a weekend')
            # A weekday is NOT proof the exchange is open; later live calendar check required.
            with con:
                con.execute("INSERT INTO meta(key,value) VALUES ('armed_day1_date',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(start.isoformat(),))
            print('DAY1 ARMED (NOT STARTED):',start,'| EXCHANGE CALENDAR UNVERIFIED')
        else:
            with con:
                con.execute("INSERT INTO meta(key,value) VALUES ('pending_reconciliation','NO') ON CONFLICT(key) DO UPDATE SET value='NO'")
            print('POSITION RECONCILED: QQQM 1 share | broker average $276.73')
        print('BROKER HELD:',held,'| SELLABLE:',sellable,'| SETTLED:',settled,'| PRIOR BUY:',prior_buy)
        print('CYCLE DAY: 0 | NO TRADING DAY ADVANCED | ZERO ORDERS SENT | EXECUTION BLOCKED')
    finally: con.close()

if __name__=='__main__': main()
