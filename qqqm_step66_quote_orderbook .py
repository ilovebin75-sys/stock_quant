#!/usr/bin/env python3
"""STEP66 QQQM read-only quote + orderbook inspector. Never submits orders."""
import argparse
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path('qqqm_state/cycle_ledger.sqlite3')
PROFILE = 'quant_bin'


def run_readonly(parts, timeout):
    cli = shutil.which('kiwoomcli') or str(Path.home() / '.local/bin/kiwoomcli')
    cmd = [cli, 'overseas', *parts, '--exchange', 'NASDAQ', '--code', 'QQQM',
           '--profile', PROFILE, '--format', 'json']
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if p.returncode != 0:
        raise RuntimeError(f'{parts[0]} read failed (exit {p.returncode}): {p.stderr[:350]}')
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f'{parts[0]} response is not JSON') from e
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        raise RuntimeError(f'{parts[0]} API did not confirm success: {str(data)[:350]}')
    return data


def signed_directional_price(value, name):
    if not isinstance(value, (str, int, float)):
        raise ValueError(f'{name}: missing or invalid price')
    try:
        v = Decimal(str(value))
    except InvalidOperation as e:
        raise ValueError(f'{name}: invalid decimal') from e
    if not v.is_finite() or v == 0:
        raise ValueError(f'{name}: zero or nonfinite price')
    # Kiwoom overseas quotes can use +/- to signal direction. This is not
    # automatically valid for other fields or other API endpoints.
    return abs(v)


def ledger_status():
    try:
        con = sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True)
        try:
            return dict(con.execute('SELECT key,value FROM meta'))
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--timeout', type=int, default=20)
    args = ap.parse_args()
    print('STEP66 | QQQM QUOTE + ORDERBOOK | READ ONLY')
    print('CAPTURED NY:', datetime.now(ZoneInfo('America/New_York')).isoformat())
    meta = ledger_status()
    print('LEDGER EXECUTION:', meta.get('execution', 'UNAVAILABLE'))
    print('CYCLE DAY:', meta.get('cycle_day', 'UNAVAILABLE'))
    try:
        from qqqm_auto_control import locked, read_state
        with locked():
            print('CONTROL:', read_state().get('mode', 'UNKNOWN'))
    except Exception as e:
        print('CONTROL: UNVERIFIED (' + type(e).__name__ + ')')
    try:
        quote = run_readonly(['quotes', 'info'], args.timeout)
        book = run_readonly(['orderbooks', 'list'], args.timeout)
        if quote.get('stk_cd') != 'QQQM' or quote.get('stex_tp') != 'ND':
            raise ValueError('Quote instrument/exchange mismatch')
        price = signed_directional_price(quote.get('cur_prc'), 'cur_prc')
        limit = (price * Decimal('1.10')).quantize(Decimal('0.01'), rounding=ROUND_UP)
        print('QUOTE CURRENT PRICE: $' + str(price))
        print('A LOC +10% LIMIT: $' + format(limit, '.2f'))
        print('ORDERBOOK RESPONSE KEYS:', ', '.join(sorted(book.keys())))
        # Print a short, redacted field/value preview for identifying bid/ask and time.
        for k, v in book.items():
            kl = k.lower()
            if k in ('return_code', 'return_msg', 'stex_tp', 'stk_cd') or any(
                token in kl for token in ('bid', 'ask', 'pric', 'tm', 'dt', 'time', 'date')
            ):
                s = json.dumps(v, ensure_ascii=False)
                print(f'ORDERBOOK {k}: {s[:200]}')
        print('FRESHNESS: UNVERIFIED (quote response lacks authenticated timestamp)')
        print('ORDERBOOK VALIDATION: PENDING FIELD MAPPING')
    except (RuntimeError, ValueError, subprocess.TimeoutExpired, OSError) as e:
        print('READ-ONLY CHECK FAILED:', str(e)[:450])
    print('ORDER: BLOCKED | ZERO ORDER CALLS | ZERO LEDGER WRITES')
    print('NOT VERIFIED: exchange session, LOC cutoff, funds, open orders, fills')


if __name__ == '__main__':
    main()
