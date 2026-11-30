#!/usr/bin/env python3
"""STEP49: extend QQQM SQLite ledger with safe live-order journal schema.

No broker calls, no orders, no fake fills, no trading-day advancement.
Existing position/cycle state is never modified. Schema changes are idempotent.
"""
import argparse
import sqlite3
from pathlib import Path

DB = Path('qqqm_state/cycle_ledger.sqlite3')
REQUIRED = {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED'}


def connect():
    if not DB.is_file():
        raise SystemExit('BLOCKED: STEP46 ledger not found')
    con = sqlite3.connect(str(DB), timeout=10)
    con.execute('PRAGMA busy_timeout=10000')
    return con


def verify(con):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'meta','fills','trading_days','cycle_rollovers'} <= tables:
        raise SystemExit('BLOCKED: unexpected STEP46 database schema')
    m = dict(con.execute('SELECT key,value FROM meta'))
    for key, expected in REQUIRED.items():
        if m.get(key) != expected:
            raise SystemExit(f'BLOCKED: unexpected {key}')
    if m.get('pending_reconciliation') != 'YES':
        raise SystemExit('BLOCKED: expected pending reconciliation; review ledger before proceeding')
    return m


def prepare(con):
    # Separate journal: no modifications to STEP46 meta, fills or trading_days.
    with con:
        con.execute('''CREATE TABLE IF NOT EXISTS live_order_intents (
            intent_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL CHECK(symbol='QQQM'),
            trade_date TEXT NOT NULL,
            cycle_number INTEGER NOT NULL CHECK(cycle_number>0),
            bucket TEXT NOT NULL CHECK(bucket IN ('A','B','TP','DAY40')),
            side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
            qty INTEGER NOT NULL CHECK(qty>0),
            status TEXT NOT NULL CHECK(status IN
                ('PREPARED','SUBMITTING','UNKNOWN','ACCEPTED','PARTIAL','FILLED','CANCELED','REJECTED')),
            broker_order_ref TEXT,
            created_utc TEXT NOT NULL,
            updated_utc TEXT NOT NULL,
            UNIQUE(trade_date,cycle_number,bucket)
        )''')
        con.execute('''CREATE TABLE IF NOT EXISTS broker_fill_events (
            event_id TEXT PRIMARY KEY,
            intent_id TEXT,
            trade_date TEXT NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
            qty INTEGER NOT NULL CHECK(qty>0),
            price TEXT NOT NULL,
            verified_utc TEXT NOT NULL,
            FOREIGN KEY(intent_id) REFERENCES live_order_intents(intent_id)
        )''')
        con.execute('''CREATE TABLE IF NOT EXISTS market_day_evidence (
            trade_date TEXT PRIMARY KEY,
            exchange TEXT NOT NULL CHECK(exchange='NASDAQ'),
            session_closed INTEGER NOT NULL CHECK(session_closed IN (0,1)),
            evidence_source TEXT NOT NULL,
            verified_utc TEXT NOT NULL
        )''')
        con.execute('''CREATE TABLE IF NOT EXISTS journal_version (
            name TEXT PRIMARY KEY, version INTEGER NOT NULL)''')
        con.execute("INSERT OR IGNORE INTO journal_version VALUES ('step49',1)")
    print('STEP49 JOURNAL SCHEMA READY | NO POSITION/CYCLE CHANGES')


def status(con, m):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    ready = {'live_order_intents','broker_fill_events','market_day_evidence','journal_version'} <= tables
    print('QQQM LIVE JOURNAL |', 'READY' if ready else 'NOT PREPARED')
    print(f"SHARES: {m.get('shares')} | CYCLE: {m.get('cycle_number')} | DAY: {m.get('cycle_day')}")
    print('RECONCILIATION:', m.get('pending_reconciliation'))
    if ready:
        for table in ('live_order_intents','broker_fill_events','market_day_evidence'):
            print(table.upper()+':', con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
    print('TRADING DAY ADVANCE: NOT ENABLED')
    print('BROKER ORDERS: NOT IMPLEMENTED | EXECUTION BLOCKED')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=('prepare','status'))
    args=ap.parse_args()
    with connect() as con:
        m=verify(con)
        if args.action=='prepare':
            prepare(con)
        status(con,m)

if __name__=='__main__':
    main()
