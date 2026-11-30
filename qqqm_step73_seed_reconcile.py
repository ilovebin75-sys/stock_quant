#!/usr/bin/env python3
"""STEP73: read-only QQQM seed fill reconciliation. Never places orders/writes DB."""
import json
import sqlite3
import subprocess
from decimal import Decimal
from pathlib import Path

DB = Path.home() / 'stock_quant/qqqm_state/cycle_ledger.sqlite3'
ORDER = '000042873'
DATE = '20261105'

def broker(args):
    cmd = ['kiwoomcli', 'overseas', 'accounts', *args, '--profile', 'quant_bin', '--format', 'json', '--named']
    p = subprocess.run(cmd, text=True, capture_output=True, timeout=45)
    if p.returncode:
        raise RuntimeError('Broker query failed: ' + (p.stderr or p.stdout)[:180])
    obj = json.loads(p.stdout)
    if not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        raise RuntimeError('Broker response not successful')
    rows = obj.get('결과리스트')
    if not isinstance(rows, list):
        raise RuntimeError('Broker list missing')
    return rows

def check(rows, source):
    matches = [r for r in rows if str(r.get('주문번호', '')).zfill(9) == ORDER]
    if len(matches) != 1:
        raise RuntimeError(f'{source}: expected one matching order, got {len(matches)}')
    r = matches[0]
    if str(r.get('종목코드')) != 'QQQM' or r.get('매도매수구분명') != '매수':
        raise RuntimeError(f'{source}: symbol or side mismatch')
    if int(r['주문수량']) != 1 or int(r['체결수량']) != 1 or int(r['주문잔량']) != 0:
        raise RuntimeError(f'{source}: quantity mismatch')
    if Decimal(str(r['체결단가'])) != Decimal('276.73'):
        raise RuntimeError(f'{source}: price mismatch')
    if '주문일' in r and str(r['주문일']) != DATE:
        raise RuntimeError(f'{source}: date mismatch')
    if source == 'daily' and r.get('주문상태명') != '체결완료':
        raise RuntimeError('daily: not fully filled')
    return r

def main():
    print('STEP73 | SEED FILL RECONCILIATION | READ ONLY')
    if not DB.is_file():
        raise RuntimeError('Ledger file not found')
    with sqlite3.connect('file:' + str(DB) + '?mode=ro', uri=True) as con:
        meta = dict(con.execute('SELECT key,value FROM meta'))
        seed = con.execute("SELECT day,side,bucket,qty,price FROM fills WHERE fill_id=?", ('SEED_20261105_QQQM_1_2767300',)).fetchone()
        events = con.execute('SELECT COUNT(*) FROM broker_fill_events').fetchone()[0]
        intents = con.execute('SELECT COUNT(*) FROM live_order_intents').fetchone()[0]
    expected = ('2026-11-05', 'BUY', 'SEED', 1, '276.7300')
    if not seed or (seed[0], seed[1], seed[2], seed[3], Decimal(seed[4])) != (expected[0], expected[1], expected[2], expected[3], Decimal(expected[4])):
        raise RuntimeError('Seed ledger row mismatch')
    if any(meta.get(k) != v for k,v in {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED','shares':'1','total_cost':'276.7300','cycle_day':'0'}.items()):
        raise RuntimeError('Ledger metadata mismatch')
    if events or intents:
        raise RuntimeError('Unexpected existing journal events or intents; manual review needed')
    print('LEDGER SEED: 1 BUY @ 276.73 | DAY 0')
    daily = broker(['order-fills-daily','--date',DATE,'--order','filled-desc','--side','buy','--exchange','NASDAQ','--code','QQQM','--pages','2'])
    period = broker(['orders-by-period','--from',DATE,'--to','20261106','--side','all','--exchange','NASDAQ','--code','QQQM','--pages','2'])
    check(daily, 'daily')
    check(period, 'period')
    # Any additional orders in the target window require manual investigation.
    if len(daily) != 1 or len(period) != 1:
        raise RuntimeError('Additional broker order rows detected; manual review needed')
    print('BROKER ORDER:', ORDER)
    print('DAILY/PERIOD: MATCH | BUY 1 @ 276.73 | REMAINING 0')
    print('RESULT: HISTORICAL SEED VERIFIED (NOT RE-APPLIED)')
    print('BROKER FILL EVENTS:', events, '| LIVE INTENTS:', intents)
    print('ORDER: BLOCKED | ZERO ORDER CALLS | ZERO LEDGER WRITES')
    print('NOTE: This is not a live fill-sync or complete duplicate-order guard.')

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('BLOCKED:', type(exc).__name__, str(exc))
        print('ZERO ORDER CALLS | ZERO LEDGER WRITES')
        raise SystemExit(1)
