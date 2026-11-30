#!/usr/bin/env python3
"""STEP 41: Read-only Kiwoom daily fills audit since US-market strategy start.

Never places orders. Never claims broker reconciliation from empty daily fills.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

START = date(2026, 11, 3)
ROOT = Path('step23_kiwoom_results')
CONFIG = ROOT / 'step40_strategy_config.json'
LEDGER = ROOT / 'strategy_001_ledger.json'
OUTPUT = ROOT / 'step41_post_start_fills_redacted.json'
EMPTY_RE = re.compile(r'\[2000\].*?571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', re.S)


def run_daily(cli, profile, day, timeout):
    args = [cli, 'overseas', 'accounts', 'order-fills-daily', '--date', day.strftime('%Y%m%d'),
            '--order', 'filled-desc', '--side', 'all', '--profile', profile, '--format', 'json']
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return {'status': 'UNVERIFIED_CLI_FAILURE'}
    # Do not persist stdout/stderr; these can contain account identifiers.
    if result.returncode != 0:
        message = (result.stderr or '') + '\n' + (result.stdout or '')
        if EMPTY_RE.search(message):
            return {'status': 'NO_FILLS_ENDPOINT_REPORTED'}
        return {'status': 'UNVERIFIED_CLI_ERROR', 'exit_code': result.returncode}
    try:
        payload = json.loads(result.stdout)
    except (ValueError, TypeError):
        return {'status': 'UNVERIFIED_INVALID_JSON'}
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        return {'status': 'UNVERIFIED_API_RESPONSE'}
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        return {'status': 'UNVERIFIED_MISSING_RESULT_LIST'}
    if len(rows) == 0:
        return {'status': 'EMPTY_RESULT_LIST_ENDPOINT_ONLY', 'row_count': 0}
    # Do not deduplicate or sum unidentified fills; save only count.
    return {'status': 'FILLS_PRESENT_RECONCILIATION_REQUIRED', 'row_count': len(rows)}


def safe_write(payload):
    ROOT.mkdir(exist_ok=True)
    temp = OUTPUT.with_suffix('.tmp')
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.chmod(temp, 0o600)
    os.replace(temp, OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--to-date', help='US-market date YYYYMMDD; defaults to current New York date')
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--max-days', type=int, default=7)
    args = parser.parse_args()
    if not (5 <= args.timeout <= 120 and 1 <= args.max_days <= 31):
        parser.error('timeout must be 5..120; max-days must be 1..31')
    today_ny = datetime.now(ZoneInfo('America/New_York')).date()
    try:
        end = datetime.strptime(args.to_date, '%Y%m%d').date() if args.to_date else today_ny
    except ValueError:
        parser.error('Invalid --to-date; expected YYYYMMDD')
    if args.to_date and end > today_ny:
        parser.error('Requested end date is in the future in New York; cannot verify future fills')
    if args.to_date and end < START:
        parser.error('Requested end date precedes strategy start')
    pending_start = today_ny < START
    if (end - START).days + 1 > args.max_days:
        parser.error('Date span exceeds --max-days; audit in short ranges and reconcile separately')

    checks = {}
    blockers = ['Broker start-of-strategy holdings NOT established',
                'Historical strategy attribution and cumulative fills NOT reconciled',
                'Open orders, current cash, quote freshness and market calendar NOT rechecked',
                'No real-order authorization is possible from this script']
    checks['start_date'] = START.isoformat()
    checks['strategy_config'] = 'PRESENT_UNVALIDATED' if CONFIG.is_file() else 'MISSING'
    checks['local_ledger'] = 'PRESENT_NOT_RECONCILED' if LEDGER.is_file() else 'MISSING'
    if not CONFIG.is_file() or not LEDGER.is_file():
        blockers.append('Required local configuration or ledger missing')
    days = {}
    if pending_start:
        blockers.append('Strategy start date has not yet arrived in New York; no broker reads attempted')
    elif args.confirm_real_read:
        cli = shutil.which('kiwoomcli')
        if not cli:
            blockers.append('kiwoomcli not found in PATH')
        else:
            for offset in range((end - START).days + 1):
                day = START + timedelta(days=offset)
                days[day.strftime('%Y%m%d')] = run_daily(cli, args.profile, day, args.timeout)
    else:
        blockers.append('Broker reads not authorized: add --confirm-real-read')
    all_empty = bool(days) and all(v['status'] in
        ('NO_FILLS_ENDPOINT_REPORTED', 'EMPTY_RESULT_LIST_ENDPOINT_ONLY') for v in days.values())
    checks['selected_dates_all_reported_empty'] = all_empty
    checks['date_window_status'] = 'PENDING_START_DATE' if pending_start else 'DATE_WINDOW_REACHED'
    checks['full_historical_reconciliation'] = 'NOT_VERIFIED'
    payload = {'step': 41, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
               'start_date_us_market': START.isoformat(), 'end_date_us_market': end.isoformat(),
               'profile_alias': args.profile, 'daily_results': days, 'checks': checks,
               'blockers': blockers, 'execution_approved': False, 'real_orders_enabled': False}
    safe_write(payload)
    print('STEP41: PENDING_START_DATE (NEW YORK DATE BEFORE STRATEGY START)' if pending_start else 'STEP41: BLOCKED (POST-START BROKER RECONCILIATION INCOMPLETE)')
    print('Current New York date:', today_ny.isoformat())
    print('Strategy start (US market):', START.isoformat())
    if pending_start:
        print('No daily fill queries performed; rerun on or after New York 2026-11-03.')
    for day, result in days.items():
        print(day + ':', result['status'], '(rows: ' + str(result.get('row_count', '?')) + ')')
    print('Selected dates all reported empty:', all_empty)
    print('Starting holdings: NOT VERIFIED')
    print('Full broker reconciliation: NOT VERIFIED')
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
