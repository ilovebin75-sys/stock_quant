#!/usr/bin/env python3
"""STEP49: Kiwoom overseas pre-trade READ-ONLY diagnostics. Never submits orders."""
import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path('step23_kiwoom_results')
START = '2026-11-03'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
NO_OPEN = re.compile(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다\.', re.S)
NO_FILLS = re.compile(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', re.S)

def command(args, timeout):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 'UNVERIFIED_COMMAND_FAILURE', None
    if p.returncode != 0:
        if len(args) > 3 and args[3] == 'open-orders' and NO_OPEN.search(p.stderr):
            return 'NO_OPEN_ORDERS_ENDPOINT_REPORTED', None
        if len(args) > 3 and args[3] == 'order-fills-daily' and NO_FILLS.search(p.stderr):
            return 'NO_FILLS_ENDPOINT_REPORTED', None
        return 'UNVERIFIED_CLI_ERROR', None
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        return 'UNVERIFIED_INVALID_JSON', None
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return 'UNVERIFIED_API_RESPONSE', None
    rows = data.get('result_list')
    if not isinstance(rows, list):
        return 'UNVERIFIED_RESULT_LIST', None
    return 'SUCCESS', rows

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--timeout', type=int, default=25)
    a = parser.parse_args()
    if not a.confirm_real_read:
        parser.error('Read-only broker API access requires --confirm-real-read')
    if not 5 <= a.timeout <= 90:
        parser.error('--timeout must be 5..90 seconds')
    if not shutil.which('kiwoomcli'):
        parser.error('kiwoomcli not found; export PATH="$HOME/.local/bin:$PATH"')
    ny = dt.datetime.now(ZoneInfo('America/New_York')).date()
    config = BASE / 'step40_strategy_config.json'
    evidence = BASE / 'step46_manual_holdings_evidence_redacted.json'
    ledger = BASE / 'strategy_001_ledger.json'
    config_status = 'MISSING_OR_INVALID'
    if config.is_file():
        try:
            obj = json.loads(config.read_text(encoding='utf-8'))
            if isinstance(obj, dict):
                config_status = 'PRESENT_SCHEMA_NOT_INDEPENDENTLY_VERIFIED'
                # The config schema is intentionally not assumed from earlier versions.
        except (OSError, ValueError):
            pass
    prefix = ['kiwoomcli', 'overseas', 'accounts']
    def get(endpoint, extra=None):
        return command(prefix + [endpoint] + (extra or []) + ['--profile', a.profile, '--format', 'json'], a.timeout)
    balance_status, balance_rows = get('balance')
    balance_count = len(balance_rows) if balance_rows is not None else None
    matches = {s: 0 for s in SYMBOLS}
    if balance_rows is not None:
        for row in balance_rows:
            if isinstance(row, dict):
                code = str(row.get('stk_cd', '')).strip().upper()
                if code in matches:
                    matches[code] += 1
    cash_status, cash_rows = get('cash')
    usd_orderable = None
    if cash_status == 'SUCCESS':
        for row in cash_rows:
            if isinstance(row, dict) and str(row.get('crnc_code', '')).upper() == 'USD':
                try:
                    amount = float(str(row.get('fc_ord_alowa', '')).replace(',', ''))
                    if amount >= 0:
                        usd_orderable = amount
                except (TypeError, ValueError):
                    pass
    open_status, open_rows = get('open-orders')
    if open_status == 'SUCCESS':
        open_status = 'EMPTY_SUCCESS_RESPONSE' if not open_rows else 'OPEN_ORDERS_PRESENT'
    # Query only completed New York dates. A calendar day is not a verified full-session reconciliation.
    yesterday = ny - dt.timedelta(days=1)
    fill_date = yesterday.strftime('%Y%m%d') if yesterday >= dt.date.fromisoformat(START) else None
    fills_status = 'PENDING_COMPLETED_NEW_YORK_DATE'
    fills_count = None
    if fill_date:
        fills_status, fills_rows = get('order-fills-daily', ['--date', fill_date, '--order', 'filled-desc', '--side', 'all'])
        if fills_status == 'SUCCESS':
            fills_count = len(fills_rows)
            fills_status = 'EMPTY_SUCCESS_RESPONSE' if not fills_rows else 'FILLS_PRESENT_REQUIRES_ATTRIBUTION'
    cash_check = 'UNVERIFIED'
    if usd_orderable is not None:
        cash_check = 'AT_LEAST_3000_INDICATIVE_ONLY' if usd_orderable >= 3000 else 'BELOW_3000_INDICATIVE_ONLY'
    report = {
        'step': 49, 'status': 'BLOCKED_PRETRADE_READONLY', 'strategy_start_ny': START,
        'current_ny_date': ny.isoformat(), 'config': config_status,
        'manual_current_holdings_evidence': 'FILE_PRESENT_CURRENT_ONLY' if evidence.is_file() else 'MISSING',
        'ledger': 'PRESENT_UNRECONCILED' if ledger.is_file() else 'MISSING',
        'balance_endpoint': balance_status, 'balance_row_count': balance_count,
        'target_exact_match_counts': matches, 'balance_scope': 'UNVERIFIED',
        'cash_endpoint': cash_status, 'usd_orderable_at_least_3000': cash_check,
        'open_orders': open_status, 'completed_ny_date_checked': fill_date,
        'fills': fills_status, 'fills_row_count': fills_count,
        'historical_starting_holdings': 'NOT_VERIFIED',
        'broker_reconciliation': 'NOT_COMPLETE',
        'order_submission': 'DISABLED_NOT_IMPLEMENTED',
    }
    BASE.mkdir(parents=True, exist_ok=True)
    dest = BASE / 'step49_pretrade_readonly_redacted.json'
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STEP49: BLOCKED (PRE-TRADE READ-ONLY GATE)')
    for key in ('strategy_start_ny','current_ny_date','config','manual_current_holdings_evidence','ledger',
                'balance_endpoint','balance_row_count','target_exact_match_counts','balance_scope',
                'cash_endpoint','usd_orderable_at_least_3000','open_orders',
                'completed_ny_date_checked','fills','fills_row_count','historical_starting_holdings','broker_reconciliation'):
        print(f'{key}: {report[key]}')
    print(f'Status: {dest}')
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
