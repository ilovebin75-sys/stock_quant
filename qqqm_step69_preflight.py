#!/usr/bin/env python3
"""STEP69 QQQM read-only preflight. No order transport or ledger writes."""
import json
import re
import sqlite3
import subprocess
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path

DB = Path.home() / 'stock_quant' / 'qqqm_state' / 'cycle_ledger.sqlite3'
PROFILE = 'quant_bin'


def cli(args):
    p = subprocess.run(['kiwoomcli', 'overseas', *args], capture_output=True, text=True, timeout=40)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def amount(value):
    try:
        x = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError('invalid amount')
    if not x.is_finite() or x < 0:
        raise ValueError('invalid amount')
    return x


def main():
    print('STEP69 | QQQM INTEGRATED PREFLIGHT | READ ONLY')
    reasons = []
    try:
        from qqqm_auto_control import locked, read_state
        with locked():
            control = read_state()
        mode = control.get('mode', 'UNKNOWN')
    except Exception as exc:
        mode = 'UNKNOWN'
        reasons.append('CONTROL UNREADABLE: ' + type(exc).__name__)
    print('CONTROL:', mode)
    if mode != 'REVIEW_REQUIRED':
        reasons.append('CONTROL NOT RELEASED: ' + mode)

    try:
        con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
        try:
            meta = dict(con.execute('SELECT key, value FROM meta'))
            unresolved = con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status IN ('PREPARED','SUBMITTING','UNKNOWN','ACCEPTED','PARTIAL')").fetchone()[0]
        finally:
            con.close()
        print('LEDGER:', 'execution=' + str(meta.get('execution')), 'cycle_day=' + str(meta.get('cycle_day')), 'shares=' + str(meta.get('shares')))
        print('UNRESOLVED LOCAL INTENTS:', unresolved)
        if meta.get('symbol') != 'QQQM' or meta.get('profile') != PROFILE:
            reasons.append('LEDGER IDENTITY MISMATCH')
        if meta.get('execution') != 'BLOCKED':
            reasons.append('UNEXPECTED LEDGER EXECUTION FLAG')
        if meta.get('pending_reconciliation') != 'NO':
            reasons.append('POSITION RECONCILIATION REQUIRED')
        if unresolved:
            reasons.append('UNRESOLVED LOCAL ORDER INTENTS')
    except (OSError, sqlite3.Error) as exc:
        reasons.append('LEDGER UNAVAILABLE: ' + type(exc).__name__)

    loc = None
    try:
        rc, out, err = cli(['quotes', 'info', '--exchange', 'NASDAQ', '--code', 'QQQM', '--profile', PROFILE, '--format', 'json'])
        q = json.loads(out) if rc == 0 else {}
        if str(q.get('return_code')) != '0' or q.get('stk_cd') != 'QQQM' or q.get('stex_tp') != 'ND':
            raise ValueError('quote API invalid')
        raw = Decimal(str(q['cur_prc']))
        if not raw.is_finite() or raw == 0:
            raise ValueError('quote invalid')
        current = abs(raw)
        loc = (current * Decimal('1.10')).quantize(Decimal('0.01'), rounding=ROUND_UP)
        print('QUOTE (FRESHNESS UNVERIFIED):', current)
        print('A LOC +10% (INDICATIVE):', loc)
    except (ValueError, KeyError, InvalidOperation, subprocess.TimeoutExpired) as exc:
        reasons.append('QUOTE UNAVAILABLE: ' + type(exc).__name__)

    try:
        rc, out, err = cli(['accounts', 'cash', '--profile', PROFILE, '--format', 'json', '--named'])
        c = json.loads(out) if rc == 0 else {}
        if str(c.get('return_code')) != '0':
            raise ValueError('cash API invalid')
        usd = [x for x in c.get('결과리스트', []) if x.get('통화코드') == 'USD']
        if len(usd) != 1:
            raise ValueError('USD currency record ambiguous')
        buying_power = amount(usd[0]['외화주문가능금액'])
        print('USD ORDERABLE CASH:', buying_power)
        if loc is None:
            reasons.append('CANNOT ASSESS LOC FUNDING')
        elif buying_power < loc:
            print('LOC CASH SHORTFALL:', loc - buying_power)
            reasons.append('INSUFFICIENT USD BUYING POWER')
        else:
            print('LOC CASH CHECK: INDICATIVE PASS; BROKER ORDERABLE QUANTITY NOT VERIFIED')
    except (ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        reasons.append('CASH UNAVAILABLE: ' + type(exc).__name__)

    try:
        rc, out, err = cli(['accounts', 'open-orders', '--exchange', 'NASDAQ', '--code', 'QQQM', '--side', 'all', '--pages', '2', '--profile', PROFILE, '--format', 'json'])
        combined = out + '\n' + err
        if rc != 0 and '571758' in combined and '미체결내역이 없습니다' in combined:
            print('QQQM OPEN ORDERS: NONE REPORTED (571758)')
        elif rc != 0:
            reasons.append('OPEN ORDER QUERY FAILED')
            print('QQQM OPEN ORDERS: UNKNOWN')
        else:
            print('QQQM OPEN ORDERS: RESPONSE RECEIVED; STRUCTURE NOT VERIFIED')
            reasons.append('OPEN ORDER RESPONSE REQUIRES STRUCTURAL PARSING')
    except subprocess.TimeoutExpired:
        reasons.append('OPEN ORDER QUERY TIMEOUT')

    reasons.extend([
        'LIVE QUOTE TIMEZONE / FRESHNESS UNVERIFIED',
        'MARKET SESSION AND LOC CUTOFF UNVERIFIED',
        'BROKER ORDERABLE QUANTITY / FILLS UNVERIFIED',
        'NO LIVE ORDER TRANSPORT OR APPROVAL',
    ])
    print('SAFETY CHECK:')
    for r in reasons:
        print('BLOCK:', r)
    print('ORDER: BLOCKED')
    print('ZERO ORDERS | ZERO LEDGER WRITES')

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('PREFLIGHT ERROR:', type(exc).__name__, str(exc)[:180])
        print('ORDER: BLOCKED | ZERO ORDERS | ZERO LEDGER WRITES')
        raise SystemExit(1)
