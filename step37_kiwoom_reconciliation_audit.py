#!/usr/bin/env python3
"""STEP37: read-only broker history / open-order reconciliation diagnostics. NEVER places orders."""
import argparse
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from decimal import Decimal

ROOT = Path('step23_kiwoom_results')
PLAN = ROOT / 'step36_cash_capped_paper_redacted.json'
LEDGER = ROOT / 'strategy_001_ledger.json'
OUT = ROOT / 'step37_reconciliation_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')


def read_json(path):
    with path.open(encoding='utf-8') as f:
        return json.load(f)


def broker_read(cli, profile, timeout, endpoint, extra=()):
    cmd = [cli, 'overseas', 'accounts', endpoint, *extra, '--profile', profile, '--format', 'json']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return {'status': 'UNVERIFIED_TRANSPORT_ERROR'}
    # NEVER save stdout/stderr: both can contain account information.
    result = {'status': 'UNVERIFIED', 'exit_code': r.returncode}
    if r.returncode != 0:
        # Error 2000/571758 has been seen when no open orders or history;
        # do not equate it with confirmed zero orders.
        result['status'] = 'UNVERIFIED_CLI_NONZERO'
        result['known_no_data_code_seen'] = bool(re.search(r'\b2000\b|571758', r.stderr + r.stdout))
        return result
    try:
        obj = json.loads(r.stdout)
    except json.JSONDecodeError:
        result['status'] = 'UNVERIFIED_NON_JSON'
        return result
    if not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        result['status'] = 'UNVERIFIED_API_RESPONSE'
        return result
    rows = obj.get('result_list')
    if not isinstance(rows, list):
        result['status'] = 'UNVERIFIED_MISSING_RESULT_LIST'
        return result
    result['row_count'] = len(rows)
    if len(rows) == 0:
        result['status'] = 'EMPTY_RESULT_LIST_ENDPOINT_ONLY'
    else:
        result['status'] = 'ROWS_PRESENT_REQUIRES_MANUAL_RECONCILIATION'
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true', required=True)
    p.add_argument('--timeout', type=int, default=30)
    p.add_argument('--from-date', help='YYYYMMDD, start of history inspection (inclusive)')
    args = p.parse_args()
    if not 5 <= args.timeout <= 120:
        p.error('--timeout must be 5..120')
    today = datetime.now(timezone.utc).astimezone().strftime('%Y%m%d')
    # Avoid silently assuming local timezone equals US market date.
    # History dates are explicitly user supplied; no arbitrary historical zero assumption.
    if args.from_date and (not re.fullmatch(r'20\d{6}', args.from_date) or args.from_date > today):
        p.error('--from-date must be YYYYMMDD and not after local current date')
    out = {'step': 37, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
           'execution_approved': False, 'real_orders_enabled': False, 'broker_orders_sent': False,
           'checks': {}, 'blockers': []}
    checks, blockers = out['checks'], out['blockers']
    try:
        plan = read_json(PLAN)
        if plan.get('step') != 36 or plan.get('status') != 'REVIEW_ONLY' or plan.get('execution_approved') is not False:
            raise ValueError('STEP36 is not an eligible review-only plan')
        timestamp = datetime.fromisoformat(plan['checked_utc'])
        if timestamp.tzinfo is None or not timedelta(0) <= datetime.now(timezone.utc) - timestamp <= timedelta(hours=24):
            raise ValueError('STEP36 snapshot is older than 24 hours')
        budget = Decimal(str(plan['paper_budget_usd']))
        total = Decimal(str(plan['paper_total_usd']))
        cash = Decimal(str(plan['usd_orderable_cash']))
        if not all(x.is_finite() for x in (budget, total, cash)) or min(budget, total, cash) < 0:
            raise ValueError('nonfinite or negative STEP36 amount')
        if budget > min(Decimal('3000'), cash) or total > budget:
            raise ValueError('STEP36 exceeds cash or strategy cap')
        checks['step36_local_plan'] = 'PASS_BUDGET_ONLY'
        checks['step36_estimated_total_usd'] = str(total)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, json.JSONDecodeError) as exc:
        checks['step36_local_plan'] = 'INVALID_OR_STALE'
        blockers.append('STEP36 local plan requires refresh / review: ' + type(exc).__name__)
    try:
        ledger = read_json(LEDGER)
        if not isinstance(ledger, dict):
            raise ValueError('ledger is not an object')
        # Do not infer that a zero-start local ledger proves no broker fills.
        checks['local_ledger'] = 'PRESENT_NOT_BROKER_RECONCILED'
    except (OSError, ValueError, json.JSONDecodeError):
        checks['local_ledger'] = 'MISSING_OR_INVALID'
        blockers.append('Local strategy ledger missing or unreadable')
    cli = shutil.which('kiwoomcli')
    if not cli:
        checks['broker'] = 'UNAVAILABLE_CLI_NOT_FOUND'
        blockers.append('kiwoomcli not found on PATH')
    else:
        for endpoint, extra, key in [
            ('open-orders', (), 'open_orders'),
            ('order-fills-today', ('--side', 'all'), 'fills_today'),
        ]:
            checks[key] = broker_read(cli, args.profile, args.timeout, endpoint, extra)
        if args.from_date:
            checks['orders_by_period'] = broker_read(cli, args.profile, args.timeout,
                'orders-by-period', ('--from', args.from_date, '--to', today, '--side', 'all'))
        else:
            checks['orders_by_period'] = {'status': 'SKIPPED_START_DATE_NOT_SPECIFIED'}
    blockers.extend([
        'Open-order error codes or empty lists do NOT establish zero pending broker orders without endpoint-specific validation',
        'History period and pagination / completeness NOT reconciled',
        'Historical fills cannot be assigned to this strategy solely from account-wide responses',
        'Broker holdings, quote timestamps, US market holidays, fees and order state NOT fully verified',
        'No live order approval: read-only diagnostics only',
    ])
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT)
    print('STEP37: BLOCKED (BROKER RECONCILIATION INCOMPLETE)')
    for k, v in checks.items():
        print(f'{k}: {v}')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')


if __name__ == '__main__':
    main()
