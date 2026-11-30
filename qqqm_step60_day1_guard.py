#!/usr/bin/env python3
"""STEP60: Guarded QQQM DAY1 start; never sends orders or changes holdings.

Requires independently maintained XNYS exchange calendar (exchange_calendars).
Start is an explicit, idempotent ledger transition during the US regular session.
This is NOT an order authorization or automated trading scheduler.
"""
import argparse
import datetime as dt
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

DB=Path('qqqm_state/cycle_ledger.sqlite3')
NY=ZoneInfo('America/New_York')

def blocked(message): raise SystemExit('BLOCKED: '+message)

def session_check(date):
    try:
        import exchange_calendars as xcals
        import pandas as pd
    except ImportError:
        blocked('install calendar dependency: python3 -m pip install exchange-calendars')
    try:
        cal=xcals.get_calendar('XNYS')
        label=pd.Timestamp(date.isoformat())
        if not cal.is_session(label): blocked('date is not an XNYS trading session')
        opened=cal.session_open(label).to_pydatetime().astimezone(NY)
        closed=cal.session_close(label).to_pydatetime().astimezone(NY)
    except SystemExit: raise
    except Exception as e: blocked('calendar verification unavailable: '+type(e).__name__)
    return opened,closed

def inspect(con):
    required={'meta','trading_days','fills','live_order_intents','market_day_evidence'}
    tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required <= tables: blocked('missing ledger tables')
    m=dict(con.execute('SELECT key,value FROM meta'))
    for key,value in {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED','pending_reconciliation':'NO','cycle_number':'1','cycle_day':'0','cycle_start':'NOT_STARTED','pending_rollover':'NO'}.items():
        if m.get(key)!=value: blocked(f'{key} not ready (current={m.get(key)})')
    if m.get('shares')!='1' or m.get('total_cost')!='276.7300': blocked('seed position changed; manual review')
    if con.execute("SELECT COUNT(*) FROM trading_days").fetchone()[0]: blocked('trading days already recorded')
    pending=con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status IN ('PREPARED','SUBMITTING','UNKNOWN','ACCEPTED','PARTIAL')").fetchone()[0]
    if pending: blocked(f'{pending} unresolved local intents')
    try: day=dt.date.fromisoformat(m['armed_day1_date'])
    except (KeyError,ValueError): blocked('DAY1 not armed')
    return m,day

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['check','start'])
    p.add_argument('--confirm-start',action='store_true',help='Explicit permission to record DAY1; never permits orders')
    a=p.parse_args()
    if not DB.is_file(): blocked('ledger file missing')
    con=sqlite3.connect(DB,timeout=15,isolation_level=None)
    try:
        con.execute('PRAGMA busy_timeout=15000')
        m=dict(con.execute('SELECT key,value FROM meta'))
        if m.get('cycle_day')=='1' and m.get('cycle_start')==m.get('armed_day1_date'):
            print('DAY1 ALREADY STARTED |',m['cycle_start'],'| IDEMPOTENT | NO ORDERS')
            return
        m,day=inspect(con)
        opened,closed=session_check(day)
        now=dt.datetime.now(NY)
        print('STEP60 | DAY1 GUARD | NO BROKER ORDERS')
        print('ARMED:',day,'| XNYS SESSION VERIFIED')
        print('REGULAR SESSION NY:',opened.isoformat(),'to',closed.isoformat())
        print('CURRENT NY:',now.isoformat())
        if a.action=='check':
            print('CHECK ONLY | CYCLE DAY REMAINS 0 | EXECUTION BLOCKED')
            return
        if not a.confirm_start: blocked('start requires --confirm-start')
        if not (opened <= now < closed): blocked('DAY1 may start only during verified regular market session')
        # The account's open orders, cash, quotes, and broker balance MUST be rechecked
        # by a separate future execution gate. Starting DAY1 does not approve orders.
        con.execute('BEGIN IMMEDIATE')
        try:
            m2,day2=inspect(con)
            if day2!=day: blocked('armed date changed concurrently')
            con.execute('INSERT INTO trading_days(day,cycle_number,cycle_day) VALUES (?,1,1)',(day.isoformat(),))
            con.execute("UPDATE meta SET value='1' WHERE key='cycle_day'")
            con.execute("UPDATE meta SET value=? WHERE key='cycle_start'",(day.isoformat(),))
            con.execute('COMMIT')
        except BaseException:
            con.execute('ROLLBACK')
            raise
        print('DAY1 STARTED IN LEDGER:',day,'| SHARES UNCHANGED | EXECUTION BLOCKED | ZERO ORDERS')
    finally: con.close()

if __name__=='__main__': main()
