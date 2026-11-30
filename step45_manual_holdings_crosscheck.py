#!/usr/bin/env python3
"""STEP45: read-only cross-check of broker balance and user-entered app quantities.
No order endpoints; no strategy ledger modifications; not a historical baseline certification.
"""
import argparse
import json
import shutil
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
CONFIG = ROOT / 'step40_strategy_config.json'
REPORT = ROOT / 'step45_holdings_crosscheck_redacted.json'
EXPECTED = {'strategy_id':'kiwoom_us_quant_001','profile_alias':'quant_bin',
 'start_date_us_market':'2026-11-03','start_date_timezone':'America/New_York',
 'symbols':['TSLA','NVDA','QQQ'],'budget_usd':'3000.00','buy_only':True,
 'sell_existing_holdings':False,'real_orders_enabled':False}
SYMBOLS = ('TSLA','NVDA','QQQ')

def quantity(s):
    try:
        x = Decimal(s.strip())
        if not x.is_finite() or x < 0:
            raise ValueError()
        return x
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError('Enter a finite nonnegative quantity')

def main():
    ap = argparse.ArgumentParser(description='STEP45 read-only holdings cross-check; no orders')
    ap.add_argument('action', choices=['check'])
    ap.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    ap.add_argument('--confirm-real-read', action='store_true')
    ap.add_argument('--timeout', type=int, default=25)
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('--confirm-real-read is required')
    if not 1 <= args.timeout <= 120:
        ap.error('--timeout must be between 1 and 120')
    try:
        conf = json.loads(CONFIG.read_text(encoding='utf-8'))
        config_ok = isinstance(conf, dict) and all(conf.get(k) == v for k, v in EXPECTED.items())
    except (OSError, ValueError):
        config_ok = False
    print('STEP45: manual app holdings cross-check (read-only).')
    print('In Kiwoom app, view the SAME overseas account and record CURRENT quantities.')
    print('Do not enter account numbers, passwords, or tokens.')
    print('If any quantity is unclear, press Enter; it will remain UNVERIFIED.')
    app = {}
    for sym in SYMBOLS:
        while True:
            raw = input(f'{sym} current app holding quantity (blank=unknown): ').strip()
            if not raw:
                app[sym] = None
                break
            try:
                app[sym] = quantity(raw)
                break
            except argparse.ArgumentTypeError:
                print('Invalid quantity; enter a nonnegative number or blank.')
    endpoint = 'NOT_QUERIED'
    matches = {s:'UNVERIFIED' for s in SYMBOLS}
    row_count = None
    if config_ok:
        cli = shutil.which('kiwoomcli')
        if not cli:
            endpoint = 'CLI_NOT_FOUND'
        else:
            try:
                p = subprocess.run([cli,'overseas','accounts','balance','--profile',args.profile,
                                    '--format','json'],capture_output=True,text=True,
                                   timeout=args.timeout,check=False)
                if p.returncode:
                    endpoint = 'CLI_NONZERO_EXIT'
                else:
                    try:
                        obj = json.loads(p.stdout)
                    except (ValueError, TypeError):
                        obj = None
                    if not isinstance(obj,dict) or str(obj.get('return_code')) != '0':
                        endpoint = 'INVALID_RESPONSE'
                    elif not isinstance(obj.get('result_list'),list):
                        endpoint = 'INVALID_RESULT_LIST'
                    else:
                        endpoint = 'SUCCESS_SCOPE_UNVERIFIED'
                        rows = obj['result_list']
                        row_count = len(rows)
                        for sym in SYMBOLS:
                            found = [r for r in rows if isinstance(r,dict) and
                                     isinstance(r.get('stk_cd'),str) and r['stk_cd'].strip().upper()==sym]
                            if len(found) == 0:
                                matches[sym] = 'NOT_FOUND_NOT_PROOF_OF_ZERO'
                            elif len(found) > 1:
                                matches[sym] = 'MULTIPLE_ROWS_UNVERIFIED'
                            else:
                                raw = found[0].get('qty')
                                try:
                                    q = quantity(str(raw))
                                except argparse.ArgumentTypeError:
                                    matches[sym] = 'BROKER_QTY_UNPARSEABLE'
                                else:
                                    if app[sym] is None:
                                        matches[sym] = 'APP_QTY_UNKNOWN'
                                    elif q == app[sym]:
                                        matches[sym] = 'CURRENT_SNAPSHOT_MATCH_ONLY'
                                    else:
                                        matches[sym] = 'CURRENT_SNAPSHOT_MISMATCH'
            except subprocess.TimeoutExpired:
                endpoint = 'TIMEOUT'
            except OSError:
                endpoint = 'OS_ERROR'
    result = {'status':'BLOCKED','strategy_config':'MATCHED' if config_ok else 'MISSING_OR_MISMATCH',
              'balance_endpoint':endpoint,'balance_rows':row_count,
              'symbol_results':matches,
              'manual_app_quantities_provided':{s:app[s] is not None for s in SYMBOLS},
              'broker_response_scope_verified':False,
              'historical_starting_holdings_verified':False,
              'post_start_fills_reconciled':False,
              'strategy_ledger_modified':False,'orders_sent':False,
              'timestamp_utc':datetime.now(timezone.utc).isoformat()}
    ROOT.mkdir(parents=True,exist_ok=True)
    REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('\nSTEP45: BLOCKED (HISTORICAL BASELINE / BROKER RECONCILIATION INCOMPLETE)')
    print('strategy_config:',result['strategy_config'])
    print('balance_endpoint:',endpoint)
    print('balance_rows:',row_count)
    for s in SYMBOLS:
        print(f'{s}: {matches[s]}')
    print('Starting holdings: NOT VERIFIED')
    print('Strategy ledger: UNCHANGED')
    print('Status:',REPORT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
