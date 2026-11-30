#!/usr/bin/env python3
"""STEP47: read-only post-start daily fills and STEP46 evidence cross-check.

No orders, no ledger changes, no inferred historical holdings or approval.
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

ROOT = Path('step23_kiwoom_results')
CONFIG = ROOT / 'step40_strategy_config.json'
EVIDENCE = ROOT / 'step46_manual_holdings_evidence_redacted.json'
LEDGER = ROOT / 'strategy_001_ledger.json'
OUTPUT = ROOT / 'step47_post_start_crosscheck_redacted.json'
START = date(2026, 11, 3)
EMPTY_RE = re.compile(r'\[2000\].*?571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', re.S)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def check_daily(cli, profile, day, timeout):
    command = [cli, 'overseas', 'accounts', 'order-fills-daily',
               '--date', day.strftime('%Y%m%d'), '--order', 'filled-desc',
               '--side', 'all', '--profile', profile, '--format', 'json']
    try:
        response = subprocess.run(command, capture_output=True, text=True,
                                  timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {'status': 'UNVERIFIED_COMMAND_FAILURE'}
    if response.returncode != 0:
        message = (response.stderr or '') + '\n' + (response.stdout or '')
        if EMPTY_RE.search(message):
            return {'status': 'NO_FILLS_ENDPOINT_REPORTED'}
        return {'status': 'UNVERIFIED_CLI_ERROR', 'exit_code': response.returncode}
    try:
        payload = json.loads(response.stdout)
    except (TypeError, ValueError):
        return {'status': 'UNVERIFIED_INVALID_JSON'}
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        return {'status': 'UNVERIFIED_API_RESPONSE'}
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        return {'status': 'UNVERIFIED_RESULT_LIST'}
    if rows:
        return {'status': 'FILLS_PRESENT_DETAIL_RECONCILIATION_REQUIRED', 'row_count': len(rows)}
    return {'status': 'EMPTY_RESULT_LIST_ENDPOINT_ONLY', 'row_count': 0}


def write_report(report):
    ROOT.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8') as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    os.chmod(temp, 0o600)
    os.replace(temp, OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--to-date', help='YYYYMMDD New York date, default today')
    parser.add_argument('--timeout', type=int, default=30)
    args = parser.parse_args()
    if not 5 <= args.timeout <= 120:
        parser.error('--timeout must be 5..120')
    today = datetime.now(ZoneInfo('America/New_York')).date()
    try:
        end = datetime.strptime(args.to_date, '%Y%m%d').date() if args.to_date else today
    except ValueError:
        parser.error('--to-date must be YYYYMMDD')
    if end > today:
        parser.error('Future New York dates cannot be checked')
    if args.to_date and end < START:
        parser.error('End date cannot precede strategy start')
    if today >= START and (end - START).days >= 14:
        parser.error('More than 14 calendar days; use a bounded audit instead')

    config = read_json(CONFIG)
    config_ok = isinstance(config, dict) and START.isoformat() in json.dumps(config, ensure_ascii=False)
    evidence = read_json(EVIDENCE)
    evidence_ok = (isinstance(evidence, dict)
                   and evidence.get('strategy_start_date_us_market') == START.isoformat()
                   and evidence.get('profile_alias') == args.profile
                   and evidence.get('observation_scope') == 'CURRENT_APP_HOLDINGS_NOT_HISTORICAL_BASELINE'
                   and evidence.get('current_app_holdings') == {'TSLA': 0, 'NVDA': 0, 'QQQ': 0})
    days = {}
    if today < START:
        date_status = 'PENDING_NEW_YORK_START_DATE'
    elif not args.confirm_real_read:
        date_status = 'READ_PERMISSION_NOT_CONFIRMED'
    else:
        date_status = 'READ_ATTEMPTED'
        cli = shutil.which('kiwoomcli')
        if cli is None:
            date_status = 'CLI_NOT_FOUND'
        else:
            for offset in range((end - START).days + 1):
                day = START + timedelta(days=offset)
                days[day.strftime('%Y%m%d')] = check_daily(cli, args.profile, day, args.timeout)
    all_empty = bool(days) and all(item['status'] in
        ('NO_FILLS_ENDPOINT_REPORTED', 'EMPTY_RESULT_LIST_ENDPOINT_ONLY') for item in days.values())
    report = {
        'step': 47, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
        'profile_alias': args.profile, 'strategy_start_us_market': START.isoformat(),
        'current_new_york_date': today.isoformat(), 'end_date': end.isoformat(),
        'strategy_config': 'START_DATE_PRESENT' if config_ok else 'MISSING_OR_MISMATCH',
        'step46_manual_current_zero_evidence': 'VALID_CURRENT_ONLY' if evidence_ok else 'MISSING_OR_MISMATCH',
        'strategy_ledger': 'PRESENT_UNCHANGED' if LEDGER.is_file() else 'MISSING',
        'date_status': date_status, 'daily_results': days,
        'all_selected_days_empty': all_empty,
        'starting_holdings': 'NOT_VERIFIED', 'broker_balance_completeness': 'NOT_VERIFIED',
        'order_and_fill_attribution': 'NOT_RECONCILED', 'open_orders': 'NOT_RECHECKED',
        'execution_approved': False, 'broker_orders_sent_by_script': 0,
        'note': 'Empty daily fills do not establish starting holdings or authorize orders.'
    }
    write_report(report)
    print('STEP47: BLOCKED (HISTORICAL BASELINE / BROKER RECONCILIATION INCOMPLETE)')
    print('New York date:', today.isoformat())
    print('strategy_config:', report['strategy_config'])
    print('step46_manual_current_zero_evidence:', report['step46_manual_current_zero_evidence'])
    print('date_status:', date_status)
    for day, result in days.items():
        print(day + ':', result['status'], '(rows:', result.get('row_count', '?'), ')')
    print('Selected dates all reported empty:', all_empty)
    print('Starting holdings: NOT VERIFIED')
    print('Broker balance completeness: NOT VERIFIED')
    print('Strategy ledger: UNCHANGED')
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker orders sent.')


if __name__ == '__main__':
    main()
