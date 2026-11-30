#!/usr/bin/env python3
"""STEP47: read-only QQQM broker vs local ledger diagnostic. NEVER sends orders.
Does not modify the SQLite ledger or print account identifiers/raw API payloads.
"""
import argparse
import json
import shutil
import sqlite3
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path

DB = Path('qqqm_state/cycle_ledger.sqlite3')
FIELDS = ('qty', 'poss_qty', 'sell_alowq', 'pred_cntr_buyq', 'pred_cntr_sellq')

def number(x):
    if x is None or isinstance(x, bool):
        raise ValueError('missing numeric field')
    try:
        d = Decimal(str(x).strip().replace(',', ''))
    except (InvalidOperation, ValueError) as e:
        raise ValueError('invalid numeric field') from e
    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise ValueError('invalid share count')
    return int(d)

def read_cli(cli, args):
    cmd = [cli, 'overseas', 'accounts', *args, '--profile', 'quant_bin', '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, type(e).__name__
    if p.returncode:
        return None, f'CLI_EXIT_{p.returncode}'
    try:
        payload = json.loads(p.stdout)
    except ValueError:
        return None, 'INVALID_JSON'
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        return None, 'API_NOT_VERIFIED'
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        return None, 'INVALID_RESULT_LIST'
    return rows, None

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--confirm-real-read', action='store_true')
    a = ap.parse_args()
    if not a.confirm_real_read:
        ap.error('Add --confirm-real-read for REAL account read-only lookup')
    print('STEP47 QQQM RECONCILIATION | READ ONLY | EXECUTION BLOCKED')
    if not DB.exists():
        raise SystemExit('BLOCKED: local ledger missing')
    with sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True) as conn:
        meta = dict(conn.execute('SELECT key,value FROM meta'))
    if meta.get('symbol') != 'QQQM' or meta.get('profile') != 'quant_bin' or meta.get('execution') != 'BLOCKED':
        raise SystemExit('BLOCKED: unexpected ledger metadata')
    ledger_qty = number(meta.get('shares'))
    print('LEDGER QQQM SHARES:', ledger_qty)
    print('LEDGER RECONCILIATION:', meta.get('pending_reconciliation', 'UNKNOWN'))
    cli = shutil.which('kiwoomcli')
    if not cli:
        raise SystemExit('BLOCKED: kiwoomcli missing')
    rows, error = read_cli(cli, ['balance', '--pages', '0'])
    if error:
        print('BALANCE:', error)
    else:
        q = [r for r in rows if isinstance(r, dict) and str(r.get('stk_cd','')).strip().upper() == 'QQQM']
        if len(q) != 1:
            print('BALANCE: BLOCKED QQQM_ROW_COUNT=', len(q))
        else:
            try:
                vals = {k: number(q[0].get(k)) for k in FIELDS}
                print('BROKER QQQM:', ' '.join(f'{k}={v}' for k,v in vals.items()))
                consistent = vals['qty'] == vals['poss_qty'] == ledger_qty and vals['pred_cntr_buyq'] == vals['pred_cntr_sellq'] == 0
                print('QUANTITY_RECONCILIATION:', 'MATCH_CANDIDATE' if consistent else 'MISMATCH_BLOCKED')
                if consistent:
                    print('NOTE: matching quantities alone do NOT approve orders or prove all settlement/fills')
            except ValueError:
                print('BALANCE: BLOCKED INVALID_QUANTITY_FIELD')
    cash, err = read_cli(cli, ['cash'])
    if err:
        print('USD CASH:', err)
    else:
        usd = [r for r in cash if isinstance(r, dict) and str(r.get('crnc_code','')).upper() == 'USD']
        if len(usd) != 1:
            print('USD CASH: UNKNOWN/AMBIGUOUS')
        else:
            try:
                power = Decimal(str(usd[0].get('fc_ord_alowa')))
                print('USD ORDERABLE:', str(power) if power.is_finite() and power >= 0 else 'INVALID')
            except (InvalidOperation, TypeError):
                print('USD ORDERABLE: INVALID')
    print('OPEN ORDERS: NOT VERIFIED')
    print('NO LEDGER MODIFICATIONS | ZERO ORDERS SENT | EXECUTION BLOCKED')

if __name__ == '__main__':
    main()
