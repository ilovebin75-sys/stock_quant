#!/usr/bin/env python3
"""STEP55: Read-only Kiwoom US quote schema probe. NEVER places orders."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
OUTPUT = Path('step23_kiwoom_results/step55_quote_schema_redacted.json')

def safe_keys(value):
    if not isinstance(value, dict):
        return []
    # Only key names; never print values, credentials or raw broker response.
    return sorted(str(k)[:90] for k in value.keys())[:100]

def summarize(symbol, proc):
    result = {'symbol': symbol, 'exit_code': proc.returncode, 'status': 'UNVERIFIED',
              'top_level_keys': [], 'row_count': None, 'first_row_keys': [],
              'response_return_code': None}
    if proc.returncode != 0:
        result['status'] = 'CLI_NONZERO'
        return result
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError):
        result['status'] = 'NON_JSON_RESPONSE'
        return result
    if not isinstance(data, dict):
        result['status'] = 'UNEXPECTED_JSON_ROOT'
        return result
    result['top_level_keys'] = safe_keys(data)
    rc = data.get('return_code')
    if isinstance(rc, (int, str)) and str(rc) in ('0',):
        result['response_return_code'] = 0
    else:
        result['status'] = 'RETURN_CODE_NOT_SUCCESS_OR_MISSING'
        return result
    rows = data.get('result_list')
    if isinstance(rows, list):
        result['row_count'] = len(rows)
        if rows and isinstance(rows[0], dict):
            result['first_row_keys'] = safe_keys(rows[0])
        result['status'] = 'SCHEMA_READ_ONLY_NOT_PRICE_VERIFIED'
    else:
        result['status'] = 'SUCCESS_WITHOUT_RESULT_LIST_SCHEMA_UNKNOWN'
        # Other common response shapes: only report their keys, never values.
        for k in ('result', 'data', 'output'):
            if isinstance(data.get(k), dict):
                result['nested_container_name'] = k
                result['first_row_keys'] = safe_keys(data[k])
                break
    return result

def main():
    p = argparse.ArgumentParser(description='Read-only quote response field discovery; no orders')
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true', required=True)
    p.add_argument('--timeout', type=int, default=20)
    a = p.parse_args()
    if not 3 <= a.timeout <= 60:
        p.error('--timeout must be between 3 and 60')
    print('STEP55: BLOCKED (READ-ONLY QUOTE SCHEMA DISCOVERY)')
    print('No quote prices interpreted; no executable order plan; no broker orders.\n')
    results = []
    if not shutil.which('kiwoomcli'):
        print('kiwoomcli: NOT_FOUND')
    else:
        for symbol in SYMBOLS:
            cmd = ['kiwoomcli', 'overseas', 'quotes', 'info', '--exchange', 'NASDAQ',
                   '--code', symbol, '--profile', a.profile, '--format', 'json']
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=a.timeout, env=os.environ.copy())
                item = summarize(symbol, proc)
            except subprocess.TimeoutExpired:
                item = {'symbol': symbol, 'status': 'TIMEOUT'}
            except OSError:
                item = {'symbol': symbol, 'status': 'CLI_LAUNCH_FAILED'}
            results.append(item)
            print(f'{symbol}: {item["status"]}')
            print('  exit_code:', item.get('exit_code', '?'))
            print('  top_level_keys:', item.get('top_level_keys', []))
            print('  row_count:', item.get('row_count'))
            print('  first_row_keys:', item.get('first_row_keys', []))
            if 'nested_container_name' in item:
                print('  nested_container_name:', item['nested_container_name'])
    payload = {'step': 55, 'checked_at_utc': datetime.now(timezone.utc).isoformat(),
               'profile_alias': a.profile, 'exchange_argument': 'NASDAQ',
               'results': results, 'quote_freshness': 'NOT_VERIFIED',
               'broker_reconciliation': 'NOT_VERIFIED', 'execution_approved': False}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('\nQuote freshness: NOT VERIFIED')
    print('Broker reconciliation: NOT VERIFIED')
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
