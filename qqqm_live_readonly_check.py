#!/usr/bin/env python3
"""QQQM-only REAL brokerage READ-ONLY readiness diagnostics. NEVER places orders.
No simulation, paper orders, or backtesting. Requires explicit --confirm-real-read.
"""
import argparse
import json
import shutil
import subprocess
from decimal import Decimal, InvalidOperation
from datetime import datetime
from zoneinfo import ZoneInfo

PROFILE = 'quant_bin'

def dec(value):
    if value is None or isinstance(value, bool):
        raise ValueError('missing numeric value')
    try:
        v = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError('invalid numeric value') from exc
    if not v.is_finite():
        raise ValueError('nonfinite value')
    return v

def query(cli, args):
    cmd = [cli, 'overseas', 'accounts', *args, '--profile', PROFILE, '--mode', 'real', '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, type(exc).__name__
    if p.returncode != 0:
        return None, f'cli_exit_{p.returncode}'
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        return None, 'invalid_json'
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return None, 'broker_return_code_not_success'
    return data, None

def main():
    ap = argparse.ArgumentParser(description='QQQM live account READ-ONLY check; NO ORDERS')
    ap.add_argument('--confirm-real-read', action='store_true')
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('Use --confirm-real-read to permit REAL account read-only queries')
    cli = shutil.which('kiwoomcli')
    if not cli:
        raise SystemExit('BLOCKED: kiwoomcli not found. NO ORDERS SENT')
    print('QQQM LIVE READ-ONLY CHECK |', datetime.now(ZoneInfo('America/New_York')).isoformat(timespec='seconds'))
    print('PROFILE:', PROFILE, '| EXECUTION: BLOCKED')
    balance, be = query(cli, ['balance', '--pages', '0'])
    cash, ce = query(cli, ['cash'])
    if be:
        print('BALANCE: BLOCKED:', be)
    else:
        rows = balance.get('result_list')
        if not isinstance(rows, list):
            print('BALANCE: BLOCKED invalid_result_list')
        else:
            q = [r for r in rows if isinstance(r, dict) and str(r.get('stk_cd', '')).strip().upper() == 'QQQM']
            if len(q) != 1:
                print('QQQM: BLOCKED expected exactly one holdings row; found', len(q))
            else:
                r = q[0]
                try:
                    values = {k: dec(r.get(k)) for k in ('qty', 'poss_qty', 'sell_alowq', 'pred_cntr_buyq', 'pred_cntr_sellq')}
                    print('QQQM QUANTITIES:', ', '.join(f'{k}={v}' for k, v in values.items()))
                    if any(v < 0 or v != v.to_integral_value() for v in values.values()):
                        print('QQQM: BLOCKED invalid share quantities')
                    elif values['qty'] != values['poss_qty'] or values['pred_cntr_buyq'] != 0 or values['pred_cntr_sellq'] != 0:
                        print('QQQM: BLOCKED holdings/settlement mismatch requires fill reconciliation')
                    else:
                        print('QQQM: quantity fields consistent; historical fill ownership STILL UNVERIFIED')
                except ValueError:
                    print('QQQM: BLOCKED invalid quantity fields')
            print('OTHER SYMBOLS: present' if any(isinstance(r, dict) and str(r.get('stk_cd','')).strip().upper() != 'QQQM' for r in rows) else 'OTHER SYMBOLS: none reported')
    if ce:
        print('CASH: BLOCKED:', ce)
    else:
        rows = cash.get('result_list')
        usd = [r for r in rows if isinstance(r, dict) and r.get('crnc_code') == 'USD'] if isinstance(rows, list) else []
        if len(usd) != 1:
            print('CASH: BLOCKED USD row missing/ambiguous')
        else:
            try:
                power = dec(usd[0].get('fc_ord_alowa'))
                print('USD ORDERABLE:', str(power))
                if power <= 0:
                    print('BUY: BLOCKED insufficient/nonpositive buying power')
                else:
                    print('BUY: NOT APPROVED; live QQQM ask, fees and open orders not verified')
            except ValueError:
                print('CASH: BLOCKED invalid USD orderable amount')
    print('OPEN ORDERS: NOT VERIFIED; do not interpret code 571758 as empty without verified documentation')
    print('FILL HISTORY: NOT VERIFIED | EMA/CYCLE STATE: NOT VERIFIED')
    print('FINAL: EXECUTION BLOCKED | ZERO ORDERS SENT')

if __name__ == '__main__':
    main()
