#!/usr/bin/env python3
"""STEP39: read-only, date-scoped overseas fills audit. NEVER places orders."""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

OUT = Path('step23_kiwoom_results/step39_daily_fills_redacted.json')
NO_FILLS = re.compile(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', re.S)

def query_day(day, profile, timeout):
    exe = shutil.which('kiwoomcli')
    if not exe:
        return {'status': 'UNVERIFIED_CLI_NOT_FOUND'}
    argv = [exe, 'overseas', 'accounts', 'order-fills-daily',
            '--date', day.strftime('%Y%m%d'), '--order', 'filled-desc',
            '--side', 'all', '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {'status': 'UNVERIFIED_TIMEOUT'}
    except OSError:
        return {'status': 'UNVERIFIED_PROCESS_ERROR'}
    if p.returncode != 0:
        # Do not persist raw stdout/stderr (potential account information).
        if p.returncode == 1 and NO_FILLS.search(p.stderr or ''):
            return {'status': 'NO_FILLS_ENDPOINT_REPORTED', 'scope': 'this_date_only'}
        return {'status': 'UNVERIFIED_CLI_ERROR', 'exit_code': p.returncode}
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        return {'status': 'UNVERIFIED_INVALID_JSON'}
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return {'status': 'UNVERIFIED_API_RESPONSE'}
    rows = data.get('result_list')
    if not isinstance(rows, list):
        return {'status': 'UNVERIFIED_RESULT_SHAPE'}
    if len(rows) == 0:
        return {'status': 'EMPTY_SUCCESS_RESPONSE', 'row_count': 0, 'scope': 'this_date_only'}
    # Presence of fills is NOT enough to identify strategy fills; don't record sensitive rows.
    return {'status': 'FILLS_PRESENT_NEEDS_RECONCILIATION', 'row_count': len(rows),
            'scope': 'this_date_only'}

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['check'])
    ap.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    ap.add_argument('--confirm-real-read', action='store_true')
    ap.add_argument('--from-date', required=True, help='YYYYMMDD (US market date)')
    ap.add_argument('--to-date', required=True, help='YYYYMMDD (US market date)')
    ap.add_argument('--timeout', type=int, default=25)
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('read-only broker queries require --confirm-real-read')
    if not 5 <= args.timeout <= 60:
        ap.error('--timeout must be 5..60 seconds')
    try:
        start = dt.datetime.strptime(args.from_date, '%Y%m%d').date()
        end = dt.datetime.strptime(args.to_date, '%Y%m%d').date()
    except ValueError:
        ap.error('dates must be valid YYYYMMDD')
    if end < start or (end-start).days > 6:
        ap.error('choose a date range of at most 7 calendar days, inclusive')
    if end > dt.datetime.now(dt.timezone.utc).date():
        ap.error('future dates are not allowed')
    rows = []
    day = start
    while day <= end:
        result = query_day(day, args.profile, args.timeout)
        rows.append({'date': day.strftime('%Y%m%d'), **result})
        day += dt.timedelta(days=1)
    all_empty = all(r['status'] in ('NO_FILLS_ENDPOINT_REPORTED', 'EMPTY_SUCCESS_RESPONSE') for r in rows)
    payload = {
        'step': 39, 'status': 'BLOCKED', 'execution_approved': False,
        'real_orders_enabled': False, 'profile_alias': args.profile,
        'checked_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'from_date': args.from_date, 'to_date': args.to_date,
        'daily_results': rows,
        'selected_dates_all_reported_empty': all_empty,
        'historical_reconciliation_complete': False,
        'strategy_fills_attributed': False,
        'notes': [
            'Each no-fills result applies ONLY to its exact date and endpoint.',
            'A successful empty list is not proof of complete account history.',
            'Past fills outside the selected range remain unknown.',
            'No strategy start date, fill IDs, or broker-to-ledger mapping verified.',
            'Broker orders, account holdings, cash, holiday and quotes are NOT verified by this script.',
            'No order API is called. Execution always BLOCKED.'
        ]
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT)
    print('STEP39: BLOCKED (HISTORICAL RECONCILIATION INCOMPLETE)')
    for row in rows:
        print(f"{row['date']}: {row['status']}" + (f" (rows={row['row_count']})" if 'row_count' in row else ''))
    print('Selected dates all reported empty:', all_empty)
    print('Full historical reconciliation: NOT VERIFIED')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
