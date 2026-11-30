#!/usr/bin/env python3
"""STEP38: read-only endpoint-specific Kiwoom no-open-orders classifier; never sends orders."""
import argparse
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
PLAN = ROOT / 'step36_cash_capped_paper_redacted.json'
LEDGER = ROOT / 'strategy_001_ledger.json'
OUT = ROOT / 'step38_endpoint_reconciliation_redacted.json'
NO_OPEN_RE = re.compile(r'\[\s*2000\s*\].{0,80}571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다', re.S)


def read_endpoint(cli, endpoint, profile, timeout, extra=()):
    argv = [cli, 'overseas', 'accounts', endpoint, *extra, '--profile', profile, '--format', 'json']
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return {'status': 'UNVERIFIED_TRANSPORT'}
    # Never persist raw stdout, stderr, account data, or order details.
    if result.returncode != 0:
        combined = (result.stderr or '') + '\n' + (result.stdout or '')
        if endpoint == 'open-orders' and result.returncode == 1 and NO_OPEN_RE.search(combined):
            return {'status': 'NO_OPEN_ORDERS_ENDPOINT_REPORTED', 'exit_code': 1,
                    'scope': 'open-orders endpoint only, point-in-time'}
        return {'status': 'UNVERIFIED_CLI_ERROR', 'exit_code': result.returncode,
                'known_code_seen': bool(re.search(r'571758', combined))}
    try:
        payload = json.loads(result.stdout)
    except (ValueError, TypeError):
        return {'status': 'UNVERIFIED_NON_JSON', 'exit_code': result.returncode}
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        return {'status': 'UNVERIFIED_API_RESPONSE', 'exit_code': result.returncode}
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        return {'status': 'UNVERIFIED_RESPONSE_SHAPE', 'exit_code': result.returncode}
    if rows:
        return {'status': 'ROWS_PRESENT_REQUIRES_MANUAL_REVIEW', 'row_count': len(rows)}
    if endpoint == 'open-orders':
        return {'status': 'NO_OPEN_ORDERS_ENDPOINT_REPORTED', 'row_count': 0,
                'scope': 'open-orders endpoint only, point-in-time'}
    if endpoint == 'order-fills-today':
        return {'status': 'EMPTY_TODAY_ONLY', 'row_count': 0}
    return {'status': 'EMPTY_PERIOD_ENDPOINT_ONLY_NOT_HISTORY_PROOF', 'row_count': 0}


def local_checks():
    checks = {}
    try:
        plan = json.loads(PLAN.read_text(encoding='utf-8'))
        ts = datetime.fromisoformat(plan['checked_utc'])
        age = datetime.now(timezone.utc) - ts
        budget = Decimal(str(plan['paper_budget_usd']))
        total = Decimal(str(plan['paper_total_usd']))
        cash = Decimal(str(plan['usd_orderable_cash']))
        valid = (plan.get('step') == 36 and plan.get('status') == 'REVIEW_ONLY'
                 and plan.get('execution_approved') is False and ts.tzinfo is not None
                 and timedelta(0) <= age <= timedelta(hours=24)
                 and all(x.is_finite() and x >= 0 for x in (budget, total, cash))
                 and budget <= min(Decimal('3000'), cash) and total <= budget)
        checks['step36_local_budget'] = 'PASS_INDICATIVE_ONLY' if valid else 'BLOCKED_INVALID_OR_STALE'
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        checks['step36_local_budget'] = 'BLOCKED_INVALID_OR_STALE'
    try:
        ledger = json.loads(LEDGER.read_text(encoding='utf-8'))
        checks['strategy_ledger'] = 'PRESENT_NOT_BROKER_RECONCILED' if isinstance(ledger, dict) else 'INVALID'
    except (OSError, ValueError):
        checks['strategy_ledger'] = 'MISSING_OR_INVALID'
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true', required=True)
    parser.add_argument('--from-date', default='20261001', help='YYYYMMDD; period start, NOT proof of full history')
    parser.add_argument('--timeout', type=int, default=30)
    args = parser.parse_args()
    if not 5 <= args.timeout <= 120:
        parser.error('timeout must be 5..120 seconds')
    try:
        start = datetime.strptime(args.from_date, '%Y%m%d').date()
    except ValueError:
        parser.error('from-date must be valid YYYYMMDD')
    today = datetime.now().date()
    if start > today:
        parser.error('from-date must not be in the future')
    checks = local_checks()
    cli = shutil.which('kiwoomcli')
    if cli:
        checks['open_orders'] = read_endpoint(cli, 'open-orders', args.profile, args.timeout)
        checks['fills_today'] = read_endpoint(cli, 'order-fills-today', args.profile, args.timeout, ('--side', 'all'))
        checks['orders_by_period'] = read_endpoint(cli, 'orders-by-period', args.profile, args.timeout,
                                                   ('--from', args.from_date, '--to', today.strftime('%Y%m%d'), '--side', 'all'))
    else:
        for name in ('open_orders', 'fills_today', 'orders_by_period'):
            checks[name] = {'status': 'UNVERIFIED_CLI_MISSING'}
    blockers = [
        'Broker history completeness, pagination and historical fills NOT reconciled',
        'An empty open-orders endpoint is point-in-time only; recheck before any future execution',
        'Strategy ledger not independently reconciled to broker trades and order IDs',
        'Broker holdings, current quote timestamps, market holidays, fees and duplicate orders NOT fully verified',
        'Execution is disabled regardless of endpoint classifications',
    ]
    output = {'step': 38, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
              'profile_alias': args.profile, 'period_start': args.from_date,
              'execution_approved': False, 'real_orders_enabled': False,
              'broker_orders_sent': False, 'checks': checks, 'blockers': blockers}
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT)
    print('STEP38: BLOCKED (BROKER RECONCILIATION INCOMPLETE)')
    for key, value in checks.items():
        print(f'{key}: {value}')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')


if __name__ == '__main__':
    main()
