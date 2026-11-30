#!/usr/bin/env python3
"""STEP52: read-only Kiwoom account snapshot; NEVER submits orders."""
import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path('step23_kiwoom_results')
NO_OPEN = re.compile(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다\.', re.S)
NO_FILLS = re.compile(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', re.S)

def read_cli(endpoint, profile, timeout, extras=()):
    argv = ['kiwoomcli', 'overseas', 'accounts', endpoint, *extras, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 'UNVERIFIED_COMMAND_FAILURE', None
    if p.returncode:
        if endpoint == 'open-orders' and NO_OPEN.search(p.stderr):
            return 'NO_OPEN_ORDERS_ENDPOINT_REPORTED', []
        if endpoint == 'order-fills-daily' and NO_FILLS.search(p.stderr):
            return 'NO_FILLS_ENDPOINT_REPORTED', []
        return 'UNVERIFIED_CLI_ERROR', None
    try:
        obj = json.loads(p.stdout)
    except (ValueError, TypeError):
        return 'UNVERIFIED_JSON', None
    if not isinstance(obj, dict) or str(obj.get('return_code')) != '0' or not isinstance(obj.get('result_list'), list):
        return 'UNVERIFIED_RESPONSE', None
    return 'SUCCESS', obj['result_list']

def amount(v):
    try:
        d = Decimal(str(v).replace(',', ''))
        return d if d.is_finite() and d >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--timeout', type=int, default=25)
    a = p.parse_args()
    if not a.confirm_real_read:
        p.error('Pass --confirm-real-read for read-only broker access')
    if not 5 <= a.timeout <= 90:
        p.error('Timeout must be 5..90 seconds')
    if not shutil.which('kiwoomcli'):
        p.error('kiwoomcli not found: export PATH="$HOME/.local/bin:$PATH"')
    now_ny = dt.datetime.now(ZoneInfo('America/New_York'))
    completed = now_ny.date() - dt.timedelta(days=1)
    start = dt.date(2026, 11, 3)
    balance_status, balance = read_cli('balance', a.profile, a.timeout)
    counts = {s: 0 for s in ('TSLA', 'NVDA', 'QQQ')}
    if balance is not None:
        for r in balance:
            if isinstance(r, dict):
                ticker = str(r.get('stk_cd', '')).strip().upper()
                if ticker in counts:
                    counts[ticker] += 1
    cash_status, cash = read_cli('cash', a.profile, a.timeout)
    usd = []
    if cash is not None:
        for r in cash:
            if isinstance(r, dict) and str(r.get('crnc_code', '')).strip().upper() == 'USD':
                value = amount(r.get('fc_ord_alowa'))
                if value is not None:
                    usd.append(value)
    cash_gate = 'AT_LEAST_3000_INDICATIVE_ONLY' if len(usd) == 1 and usd[0] >= 3000 else ('BELOW_3000_INDICATIVE_ONLY' if len(usd) == 1 else 'UNVERIFIED')
    open_status, open_rows = read_cli('open-orders', a.profile, a.timeout)
    if open_status == 'SUCCESS':
        open_status = 'EMPTY_SUCCESS_RESPONSE' if not open_rows else 'OPEN_ORDERS_PRESENT'
    fills_date = completed.strftime('%Y%m%d') if completed >= start else None
    fills_status = 'PENDING_COMPLETED_NEW_YORK_DATE'
    fills_count = None
    if fills_date:
        fills_status, rows = read_cli('order-fills-daily', a.profile, a.timeout, ('--date', fills_date, '--order', 'filled-desc', '--side', 'all'))
        if fills_status == 'SUCCESS':
            fills_count = len(rows)
            fills_status = 'EMPTY_SUCCESS_RESPONSE' if not rows else 'FILLS_PRESENT_NEEDS_RECONCILIATION'
    report = {
        'step': 52, 'status': 'BLOCKED_READONLY_SNAPSHOT', 'checked_at_ny': now_ny.isoformat(),
        'strategy_start_ny': start.isoformat(), 'balance_endpoint': balance_status,
        'balance_rows': len(balance) if balance is not None else None,
        'target_exact_matches': counts, 'balance_scope': 'UNVERIFIED',
        'cash_endpoint': cash_status, 'usd_orderable_at_least_3000': cash_gate,
        'open_orders': open_status, 'completed_ny_date_checked': fills_date,
        'fills': fills_status, 'fills_row_count': fills_count,
        'historical_starting_holdings': 'NOT_VERIFIED', 'ledger_reconciliation': 'NOT_VERIFIED',
        'quote_freshness': 'NOT_CHECKED', 'broker_duplicate_order_protection': 'NOT_VERIFIED',
        'execution_approved': False, 'order_submission': 'NOT_IMPLEMENTED',
    }
    ROOT.mkdir(parents=True, exist_ok=True)
    path = ROOT / 'step52_live_readonly_snapshot_redacted.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STEP52: BLOCKED (LIVE READ-ONLY SNAPSHOT)')
    for k, v in report.items():
        if k not in ('step', 'status', 'execution_approved', 'order_submission'):
            print(f'{k}: {v}')
    print('Status:', path)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
