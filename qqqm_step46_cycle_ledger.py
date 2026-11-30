#!/usr/bin/env python3
"""QQQM live strategy cycle ledger, no broker connection or order transport.

Initializes persistent SQLite from the provisional seed. Tracks externally verified
fills and completed US trading days; never assumes a calendar day is a trading day.
"""
import argparse
import datetime as dt
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

DB = Path('qqqm_state/cycle_ledger.sqlite3')
SEED = Path('qqqm_state/initial_ledger.json')

def money(v):
    d = Decimal(str(v))
    if not d.is_finite() or d <= 0:
        raise ValueError('Price must be positive and finite')
    return d

def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute('PRAGMA busy_timeout=5000')
    c.execute('PRAGMA foreign_keys=ON')
    return c

def schema(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS trading_days(day TEXT PRIMARY KEY, cycle_number INTEGER NOT NULL, cycle_day INTEGER NOT NULL, UNIQUE(cycle_number,cycle_day));
    CREATE TABLE IF NOT EXISTS fills(fill_id TEXT PRIMARY KEY, day TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
        bucket TEXT NOT NULL CHECK(bucket IN ('A','B','TP','DAY40','SEED')),
        qty INTEGER NOT NULL CHECK(qty>0), price TEXT NOT NULL, cycle_number INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS cycle_rollovers(day TEXT PRIMARY KEY, reason TEXT NOT NULL, next_cycle INTEGER NOT NULL);
    ''')

def init(c):
    s=json.loads(SEED.read_text(encoding='utf-8'))
    if (s.get('symbol'),s.get('profile'),s.get('execution_enabled'),s.get('execution_approved')) != ('QQQM','quant_bin',False,False):
        raise ValueError('Seed must be QQQM quant_bin with execution disabled')
    if s.get('strategy_shares_provisional') != 1 or money(s.get('strategy_cost_basis_usd_provisional')) != Decimal('276.73'):
        raise ValueError('Unexpected seed position')
    if c.execute('SELECT COUNT(*) FROM meta').fetchone()[0]:
        print('EXISTS: ledger not overwritten')
        return
    c.execute('BEGIN IMMEDIATE')
    for k,v in {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED','cycle_number':'1','cycle_day':'0','cycle_start':'NOT_STARTED','shares':'1','total_cost':'276.7300','pending_reconciliation':'YES','pending_rollover':'NO'}.items():
        c.execute('INSERT INTO meta VALUES (?,?)',(k,v))
    c.execute('INSERT INTO fills VALUES (?,?,?,?,?,?,?)',('SEED_20261105_QQQM_1_2767300','2026-11-05','BUY','SEED',1,'276.7300',0))
    c.commit()
    print('CREATED:',DB)

def status(c):
    m=dict(c.execute('SELECT key,value FROM meta'))
    if not m:
        raise ValueError('Run init first')
    print('QQQM CYCLE LEDGER | NO BROKER CALLS | EXECUTION BLOCKED')
    print('SHARES:',m['shares'],'| AVG COST:',format(Decimal(m['total_cost'])/int(m['shares']),'.4f') if int(m['shares']) else 'N/A')
    print('CYCLE:',m['cycle_number'],'| DAY:',m['cycle_day'],'| START:',m['cycle_start'])
    print('PENDING RECONCILIATION:',m['pending_reconciliation'],'| PENDING ROLLOVER:',m['pending_rollover'])
    print('RECORDED FILLS:',c.execute('SELECT COUNT(*) FROM fills').fetchone()[0])
    print('AUTOMATED BUY/SELL: NOT IMPLEMENTED; ZERO ORDERS SENT')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['init','status'])
    a=p.parse_args()
    with connect() as c:
        schema(c)
        if a.action=='init': init(c)
        status(c)

if __name__=='__main__':
    main()
