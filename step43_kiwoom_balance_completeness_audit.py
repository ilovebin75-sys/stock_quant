#!/usr/bin/env python3
"""STEP43: read-only, redacted balance-response structure/completeness audit.

Never sends orders, never changes the strategy config or ledger, and never
promotes missing rows to zero holdings or approves trading.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
CONFIG = ROOT / 'step40_strategy_config.json'
REPORT = ROOT / 'step43_balance_completeness_redacted.json'
TARGETS = ('TSLA', 'NVDA', 'QQQ')
EXPECTED = {
    'strategy_id': 'kiwoom_us_quant_001',
    'profile_alias': 'quant_bin',
    'start_date_us_market': '2026-11-03',
    'start_date_timezone': 'America/New_York',
    'symbols': list(TARGETS),
    'budget_usd': '3000.00',
    'buy_only': True,
    'sell_existing_holdings': False,
    'real_orders_enabled': False,
}

def config_status():
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 'MISSING_OR_INVALID'
    return 'MATCHED' if isinstance(data, dict) and all(data.get(k) == v for k, v in EXPECTED.items()) else 'MISMATCH'

def fetch(profile, timeout):
    cli = shutil.which('kiwoomcli')
    if not cli:
        return None, 'CLI_NOT_FOUND'
    cmd = [cli, 'overseas', 'accounts', 'balance', '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, 'TIMEOUT'
    except OSError:
        return None, 'OS_ERROR'
    if p.returncode != 0:
        return None, 'CLI_NONZERO_EXIT'
    try:
        obj = json.loads(p.stdout)
    except (ValueError, TypeError):
        return None, 'INVALID_JSON'
    if not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        return None, 'API_SUCCESS_NOT_VERIFIED'
    if not isinstance(obj.get('result_list'), list):
        return None, 'RESULT_LIST_NOT_LIST'
    return obj['result_list'], 'SUCCESS'

def code_shape(value):
    """Never expose raw symbols or other broker identifiers."""
    if not isinstance(value, str):
        return 'NON_STRING_OR_MISSING'
    s = value.strip()
    if not s:
        return 'EMPTY'
    if re.fullmatch(r'[A-Za-z]{1,6}', s):
        return 'LETTERS_1_TO_6'
    if re.fullmatch(r'[A-Za-z]{1,6}\.[A-Za-z]{1,3}', s):
        return 'LETTERS_DOT_LETTERS'
    if re.fullmatch(r'[A-Za-z0-9._-]{1,20}', s):
        return 'ALNUM_OR_SYMBOLS'
    return 'OTHER_OR_LONG'

def analyze(rows):
    keys = ('stk_cd', 'qty', 'poss_qty')
    present = Counter()
    shapes = Counter()
    exact = Counter()
    non_dict = 0
    code_missing = 0
    for row in rows:
        if not isinstance(row, dict):
            non_dict += 1
            continue
        for k in keys:
            if k in row:
                present[k] += 1
        value = row.get('stk_cd')
        shapes[code_shape(value)] += 1
        if not isinstance(value, str):
            code_missing += 1
        elif value.strip().upper() in TARGETS:
            exact[value.strip().upper()] += 1
    return {
        'row_count': len(rows),
        'non_dictionary_rows': non_dict,
        'field_presence_counts': {k: present[k] for k in keys},
        'code_format_counts': dict(sorted(shapes.items())),
        'exact_target_match_counts': {s: exact[s] for s in TARGETS},
        'code_missing_or_non_string_count': code_missing,
        'result_list_empty': len(rows) == 0,
        'response_pagination_or_completeness_verified': False,
        'zero_holdings_proven': False,
        'starting_holdings_verified': False,
    }

def save(data):
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, REPORT)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--timeout', type=int, default=30)
    args = parser.parse_args()
    if not 5 <= args.timeout <= 120:
        parser.error('--timeout must be 5..120')
    cfg = config_status()
    state = 'NOT_QUERIED'
    summary = None
    if cfg != 'MATCHED':
        state = 'CONFIG_BLOCKED'
    elif not args.confirm_real_read:
        state = 'READ_NOT_CONFIRMED'
    else:
        rows, state = fetch(args.profile, args.timeout)
        if rows is not None:
            summary = analyze(rows)
    result = {
        'step': 43, 'status': 'BLOCKED',
        'checked_utc': datetime.now(timezone.utc).isoformat(),
        'strategy_start_us_market': '2026-11-03',
        'config': cfg, 'balance_endpoint': state,
        'balance_structure': summary,
        'starting_holdings_verified': False,
        'full_broker_reconciliation_verified': False,
        'execution_approved': False,
        'real_orders_enabled': False,
        'notes': [
            'This is a current snapshot, not historical opening holdings.',
            'Success of balance endpoint does not prove complete pagination or zero holdings.',
            'No raw account, ticker identifiers other than three target symbols, or quantities saved.',
            'No strategy ledger/config modified; no broker orders sent.',
        ],
    }
    save(result)
    print('STEP43: BLOCKED (BALANCE COMPLETENESS / STARTING HOLDINGS NOT VERIFIED)')
    print('strategy_config:', cfg)
    print('balance_endpoint:', state)
    if summary is not None:
        print('Balance result_list rows:', summary['row_count'])
        print('Non-dictionary rows:', summary['non_dictionary_rows'])
        print('Field presence counts:', summary['field_presence_counts'])
        print('Code format counts:', summary['code_format_counts'])
        for sym in TARGETS:
            print(f'{sym} exact matches:', summary['exact_target_match_counts'][sym])
    print('Response completeness: NOT VERIFIED')
    print('Starting holdings: NOT VERIFIED')
    print('Strategy ledger: UNCHANGED')
    print('Status:', REPORT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
