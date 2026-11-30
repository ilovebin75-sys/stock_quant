#!/usr/bin/env python3
"""STEP 40: 2026-11-03 US-market strategy start; read-only baseline review.
No broker order APIs. No changes to existing strategy ledger.
"""
import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

OUT_DIR = Path('step23_kiwoom_results')
OUT = OUT_DIR / 'step40_strategy_start_redacted.json'
CONFIG = OUT_DIR / 'step40_strategy_config.json'
START_DATE = '2026-11-03'  # US market-local trading date, not KST calendar day
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = Decimal('3000.00')


def atomic_json(path, data):
    OUT_DIR.mkdir(exist_ok=True)
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def fetch(command, profile, timeout):
    cli = shutil.which('kiwoomcli')
    if not cli:
        return None, 'CLI_NOT_FOUND'
    args = [cli, 'overseas', 'accounts', command, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, 'CLI_FAILURE_OR_TIMEOUT'
    if p.returncode != 0:
        return None, 'CLI_NONZERO_EXIT'
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        return None, 'INVALID_JSON'
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return None, 'API_NOT_CONFIRMED_SUCCESS'
    return data, 'SUCCESS'


def nonnegative(v):
    d = Decimal(str(v).strip().replace(',', ''))
    if not d.is_finite() or d < 0:
        raise ValueError('invalid numeric value')
    return d


def review_balance(data):
    if data is None or not isinstance(data.get('result_list'), list):
        return 'UNVERIFIED', None
    # Only exact ticker codes can establish target holdings; a missing ticker
    # is NOT proof of zero if the broker response is filtered or incomplete.
    rows = data['result_list']
    counts = {}
    ambiguous = False
    for row in rows:
        if not isinstance(row, dict):
            ambiguous = True
            continue
        code = str(row.get('stk_cd', '')).strip().upper()
        if code in SYMBOLS:
            try:
                qty = nonnegative(row['qty'])
            except (KeyError, InvalidOperation, ValueError):
                ambiguous = True
                continue
            counts[code] = counts.get(code, Decimal(0)) + qty
    if ambiguous:
        return 'UNVERIFIED_ROWS', None
    if any(q > 0 for q in counts.values()):
        return 'TARGET_HOLDINGS_PRESENT_REVIEW_REQUIRED', {k: str(v) for k, v in counts.items()}
    if counts:
        return 'MATCHED_TARGET_ROWS_ZERO_ONLY_NOT_FULL_BASELINE', {k: str(v) for k, v in counts.items()}
    return 'NO_EXACT_TARGET_ROWS_NOT_PROOF_OF_ZERO', None


def review_cash(data):
    if data is None or not isinstance(data.get('result_list'), list):
        return 'UNVERIFIED', None
    usd = [r for r in data['result_list'] if isinstance(r, dict) and str(r.get('crnc_code', '')).upper() == 'USD']
    if len(usd) != 1:
        return 'USD_ROW_NOT_UNIQUE', None
    try:
        amount = nonnegative(usd[0]['fc_ord_alowa'])
    except (KeyError, InvalidOperation, ValueError):
        return 'USD_ORDERABLE_INVALID', None
    return ('USD_ORDERABLE_AT_LEAST_STRATEGY_CAP' if amount >= BUDGET else 'USD_ORDERABLE_BELOW_STRATEGY_CAP'), amount


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['check'])
    ap.add_argument('--profile', default='quant_bin', choices=['quant_bin'])
    ap.add_argument('--confirm-real-read', action='store_true')
    ap.add_argument('--timeout', type=int, default=30)
    args = ap.parse_args()
    if not 5 <= args.timeout <= 120:
        ap.error('--timeout must be between 5 and 120')

    config = {
        'strategy_id': 'kiwoom_us_quant_001',
        'profile_alias': 'quant_bin',
        'start_date_us_market': START_DATE,
        'start_date_timezone': 'America/New_York',
        'symbols': list(SYMBOLS),
        'budget_usd': str(BUDGET),
        'buy_only': True,
        'sell_existing_holdings': False,
        'real_orders_enabled': False,
        'broker_reconciliation': 'NOT_VERIFIED',
        'note': 'Start date is a policy boundary, NOT a verified broker opening balance or fill ledger.'
    }
    # Do not overwrite a previously approved/edited strategy configuration.
    if CONFIG.exists():
        try:
            old = json.loads(CONFIG.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            print('STEP40: BLOCKED (existing config unreadable)')
            return
        if old != config:
            print('STEP40: BLOCKED (existing config differs; no overwrite)')
            return
    else:
        atomic_json(CONFIG, config)

    checks = {'start_date': 'RECORDED_2026-11-03_US_MARKET',
              'strategy_config': 'CREATED_OR_MATCHED',
              'local_ledger': 'EXISTS_NOT_RECONCILED' if (OUT_DIR / 'strategy_001_ledger.json').exists() else 'MISSING',
              'balance': 'NOT_READ', 'cash': 'NOT_READ'}
    if args.confirm_real_read:
        balance, bstatus = fetch('balance', args.profile, args.timeout)
        cash, cstatus = fetch('cash', args.profile, args.timeout)
        bcheck, counts = review_balance(balance)
        ccheck, available = review_cash(cash)
        checks['balance'] = bcheck if bstatus == 'SUCCESS' else bstatus
        checks['cash'] = ccheck if cstatus == 'SUCCESS' else cstatus
        if counts:
            checks['target_holdings_observed'] = counts
        # No cash value is saved in the redacted output.
        checks['cash_comparison_only'] = ('AT_LEAST_3000' if available >= BUDGET else 'BELOW_3000') if available is not None else 'UNVERIFIED'

    blockers = [
        'Opening holdings at strategy start have not been independently certified',
        'Broker historical fills since strategy start not reconciled to strategy ledger',
        'Open orders and reserved funds not freshly reconciled',
        'Quote freshness, market calendar and real fees not verified',
        'No live order permission; all execution remains blocked'
    ]
    output = {'step': 40, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
              'strategy_start_date_us_market': START_DATE, 'checks': checks,
              'blockers': blockers, 'execution_approved': False, 'real_orders_enabled': False}
    atomic_json(OUT, output)
    print('STEP40: BLOCKED (BASELINE AND BROKER RECONCILIATION INCOMPLETE)')
    for k, v in checks.items():
        print(f'{k}: {v}')
    print('Strategy start date (US market):', START_DATE)
    print('Config:', CONFIG)
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')


if __name__ == '__main__':
    main()
