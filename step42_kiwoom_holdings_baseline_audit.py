#!/usr/bin/env python3
"""STEP42 read-only Kiwoom holdings baseline audit; never sends orders.

Checks exact stk_cd / qty matches for TSLA, NVDA, QQQ. Absence of a
matching row is NOT evidence of zero holdings. This is a snapshot taken
when the command runs, NOT a verified 2026-11-03 opening baseline.
"""
import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

DIR = Path('step23_kiwoom_results')
CONFIG = DIR / 'step40_strategy_config.json'
REPORT = DIR / 'step42_holdings_baseline_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
START = '2026-11-03'


def save_report(data):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, REPORT)


def quantity(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('invalid quantity')
    d = Decimal(str(value).strip().replace(',', ''))
    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise ValueError('invalid nonnegative whole-share quantity')
    return d


def check_config():
    try:
        config = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 'MISSING_OR_INVALID'
    expected = {
        'strategy_id': 'kiwoom_us_quant_001',
        'profile_alias': 'quant_bin',
        'start_date_us_market': START,
        'start_date_timezone': 'America/New_York',
        'symbols': list(SYMBOLS),
        'budget_usd': '3000.00',
        'buy_only': True,
        'sell_existing_holdings': False,
        'real_orders_enabled': False,
    }
    if not isinstance(config, dict) or any(config.get(k) != v for k, v in expected.items()):
        return 'CONFIG_MISMATCH'
    return 'MATCHED'


def fetch_balance(profile, timeout):
    cli = shutil.which('kiwoomcli')
    if not cli:
        return None, 'CLI_NOT_FOUND'
    cmd = [cli, 'overseas', 'accounts', 'balance', '--profile', profile, '--format', 'json']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, 'CLI_TIMEOUT'
    except OSError:
        return None, 'CLI_OS_ERROR'
    if proc.returncode != 0:
        return None, 'CLI_NONZERO_EXIT'
    try:
        obj = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return None, 'INVALID_JSON'
    if not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        return None, 'API_SUCCESS_NOT_VERIFIED'
    if not isinstance(obj.get('result_list'), list):
        return None, 'RESULT_LIST_NOT_VERIFIED'
    return obj['result_list'], 'SUCCESS'


def review(rows):
    result = {symbol: {'status': 'NOT_FOUND_NOT_PROOF_OF_ZERO'} for symbol in SYMBOLS}
    matches = {symbol: [] for symbol in SYMBOLS}
    ambiguous_rows = 0
    for row in rows:
        if not isinstance(row, dict):
            ambiguous_rows += 1
            continue
        raw = row.get('stk_cd')
        if not isinstance(raw, str):
            ambiguous_rows += 1
            continue
        symbol = raw.strip().upper()
        if symbol in matches:
            try:
                qty = quantity(row.get('qty'))
                matches[symbol].append(qty)
            except (InvalidOperation, ValueError):
                matches[symbol].append(None)
    for symbol, found in matches.items():
        if not found:
            continue
        if any(q is None for q in found):
            result[symbol] = {'status': 'MATCHED_ROW_INVALID_QUANTITY', 'matched_rows': len(found)}
        elif len(found) != 1:
            result[symbol] = {'status': 'DUPLICATE_MATCHED_ROWS_NEED_REVIEW', 'matched_rows': len(found)}
        else:
            result[symbol] = {'status': 'EXACT_ROW_POSITIVE' if found[0] > 0 else 'EXACT_ROW_ZERO_SNAPSHOT_ONLY',
                              'observed_qty': str(found[0])}
    return result, ambiguous_rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', default='quant_bin', choices=['quant_bin'])
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--timeout', type=int, default=30)
    args = p.parse_args()
    if not 5 <= args.timeout <= 120:
        p.error('--timeout must be between 5 and 120')
    cfg = check_config()
    status = 'NOT_QUERIED'
    holdings = {s: {'status': 'NOT_QUERIED'} for s in SYMBOLS}
    ambiguous = None
    if cfg == 'MATCHED' and args.confirm_real_read:
        rows, status = fetch_balance(args.profile, args.timeout)
        if rows is not None:
            holdings, ambiguous = review(rows)
    elif not args.confirm_real_read:
        status = 'READ_NOT_CONFIRMED'
    else:
        status = 'CONFIG_BLOCKED'
    report = {
        'step': 42, 'status': 'BLOCKED',
        'checked_utc': datetime.now(timezone.utc).isoformat(),
        'config': cfg, 'balance_endpoint': status,
        'holdings_snapshot': holdings,
        'unparseable_or_unidentified_rows': ambiguous,
        'snapshot_is_verified_starting_baseline': False,
        'starting_holdings_verified': False,
        'broker_reconciliation_verified': False,
        'execution_approved': False,
        'real_orders_enabled': False,
        'notes': [
            'Snapshot is point-in-time, not historical opening holdings.',
            'No matching ticker row does not prove zero holdings.',
            'No strategy ledger or configuration was modified.',
            'No broker orders were sent.'
        ]
    }
    save_report(report)
    print('STEP42: BLOCKED (STARTING HOLDINGS BASELINE NOT VERIFIED)')
    print('strategy_config:', cfg)
    print('balance_endpoint:', status)
    for symbol in SYMBOLS:
        item = holdings[symbol]
        suffix = ' observed_qty=' + item['observed_qty'] if 'observed_qty' in item else ''
        print(f'{symbol}: {item["status"]}{suffix}')
    print('Unparseable/unidentified rows:', ambiguous if ambiguous is not None else 'NOT_CHECKED')
    print('Starting holdings: NOT VERIFIED')
    print('Strategy ledger: UNCHANGED')
    print('Status:', REPORT)
    print('Execution NOT approved; NO broker orders sent.')


if __name__ == '__main__':
    main()
