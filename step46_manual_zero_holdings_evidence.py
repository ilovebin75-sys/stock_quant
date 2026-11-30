#!/usr/bin/env python3
"""STEP46: Record user-confirmed app zero holdings as CURRENT evidence only.
No broker API calls, orders, or strategy-ledger modifications.
"""
import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

START = '2026-11-03'
TICKERS = ('TSLA', 'NVDA', 'QQQ')
BASE = Path('step23_kiwoom_results')
CONFIG = BASE / 'step40_strategy_config.json'
OUTPUT = BASE / 'step46_manual_holdings_evidence_redacted.json'


def atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    with tmp.open('w', encoding='utf-8') as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write('\n')
    os.replace(tmp, path)


def main():
    parser = argparse.ArgumentParser(description='Read-only local manual holdings evidence recorder; NEVER places orders')
    parser.add_argument('command', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-app-zero', action='store_true', help='You checked SAME account in Kiwoom app and saw zero shares for all three tickers')
    args = parser.parse_args()
    ny = datetime.now(ZoneInfo('America/New_York'))
    kr = datetime.now(ZoneInfo('Asia/Seoul'))
    config_status = 'MISSING'
    if CONFIG.is_file():
        try:
            cfg = json.loads(CONFIG.read_text(encoding='utf-8'))
            # Only check date presence; STEP40 config schema may vary.
            serialized = json.dumps(cfg, ensure_ascii=False)
            config_status = 'START_DATE_PRESENT' if (START in serialized or START.replace('-', '') in serialized) else 'START_DATE_NOT_FOUND'
        except (OSError, ValueError):
            config_status = 'UNREADABLE_OR_INVALID_JSON'
    if not args.confirm_app_zero:
        print('STEP46: BLOCKED (MANUAL APP CONFIRMATION REQUIRED)')
        print('Please verify CURRENT quantities in the SAME Kiwoom account, then rerun with --confirm-app-zero.')
        print('No files written; no broker calls or orders sent.')
        return 2
    print('You stated the CURRENT app holdings for TSLA, NVDA, QQQ are all 0 shares.')
    print('This does NOT prove holdings at the 2026-11-03 strategy inception time.')
    typed = input('To record this CURRENT observation, type CONFIRM ZERO (otherwise Enter): ').strip()
    if typed != 'CONFIRM ZERO':
        print('STEP46: BLOCKED (CONFIRMATION CANCELLED); no files written.')
        return 2
    report = {
        'step': 46,
        'status': 'BLOCKED_HISTORICAL_BASELINE_AND_BROKER_RECONCILIATION_INCOMPLETE',
        'strategy_start_date_us_market': START,
        'profile_alias': args.profile,
        'strategy_config_check': config_status,
        'observation_source': 'USER_MANUALLY_CHECKED_KIWOOM_APP_SAME_ACCOUNT',
        'observation_scope': 'CURRENT_APP_HOLDINGS_NOT_HISTORICAL_BASELINE',
        'recorded_at_new_york': ny.isoformat(timespec='seconds'),
        'recorded_at_korea': kr.isoformat(timespec='seconds'),
        'current_app_holdings': {s: 0 for s in TICKERS},
        'broker_balance_scope': 'NOT_VERIFIED',
        'starting_holdings_at_strategy_start': 'NOT_VERIFIED',
        'post_start_fills': 'NOT_RECONCILED',
        'open_orders': 'NOT_RECHECKED',
        'strategy_ledger': 'UNCHANGED',
        'real_order_approval': False,
        'broker_orders_sent': 0,
        'note': 'Current manual zero-share observation does not establish 2026-11-03 baseline. No API calls performed.',
    }
    atomic_write(OUTPUT, report)
    print('\nSTEP46: BLOCKED (HISTORICAL BASELINE / BROKER RECONCILIATION INCOMPLETE)')
    print('strategy_start_us_market:', START)
    print('strategy_config:', config_status)
    for s in TICKERS:
        print(f'{s}: CURRENT_APP_MANUAL_ZERO_NOT_HISTORICAL_BASELINE')
    print('Starting holdings: NOT VERIFIED')
    print('Post-start fills: NOT RECONCILED')
    print('Broker balance completeness: NOT VERIFIED')
    print('Strategy ledger: UNCHANGED')
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker orders sent.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
