#!/usr/bin/env python3
"""Fail-closed Kiwoom QQQM live order transport.

Requires explicit, independently produced approval file and operator flag.
This module is not a complete automated strategy or broker reconciliation system.
"""
import argparse
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'qqqm_state/cycle_ledger.sqlite3'
CONTROL = ROOT / 'qqqm_state/qqqm_control.json'
NY = ZoneInfo('America/New_York')


def stop(reason):
    raise SystemExit('BLOCKED: ' + reason)


def read_state():
    if not DB.is_file() or not CONTROL.is_file():
        stop('missing strategy ledger or control file')
    control = json.loads(CONTROL.read_text())
    with sqlite3.connect(f'file:{DB}?mode=ro', uri=True) as con:
        meta = dict(con.execute('SELECT key,value FROM meta'))
        unresolved = con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status NOT IN ('REJECTED','CANCELLED','FILLED')").fetchone()[0]
    return meta, control, unresolved


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--bucket', choices=['A','B'], required=True)
    p.add_argument('--price', required=True)
    p.add_argument('--live', action='store_true')
    args = p.parse_args()
    try:
        price = Decimal(args.price)
    except Exception:
        stop('invalid price')
    if not price.is_finite() or price <= 0:
        stop('invalid price')
    meta, control, unresolved = read_state()
    now = dt.datetime.now(NY)
    print('QQQM LIVE TRANSPORT |', args.bucket, '|', price, '|', now.isoformat())
    if meta.get('symbol') != 'QQQM' or meta.get('profile') != 'quant_bin':
        stop('wrong strategy identity')
    if unresolved:
        stop('unresolved prior intents')
    if not args.live:
        print('PREVIEW ONLY | orders sent: 0')
        return
    # Deliberate fail-closed guard: requires a separately audited execution
    # controller, broker reconciliation, market data, and LOC cutoffs.
    stop('LIVE EXECUTION NOT APPROVED: no validated execution controller')

if __name__ == '__main__':
    main()
