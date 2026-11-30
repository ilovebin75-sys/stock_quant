#!/usr/bin/env python3
"""STEP28 v3: local-only, non-trading strategy ledger initialization and simulation."""
import argparse
import json
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
FILE = ROOT / 'strategy_001_ledger.json'
BUDGET = Decimal('3000.00')
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')

def money(x):
    try:
        v = Decimal(str(x))
    except InvalidOperation:
        raise ValueError('Invalid amount')
    if not v.is_finite() or v < 0 or v.as_tuple().exponent < -2:
        raise ValueError('Amount must be nonnegative USD with at most 2 decimals')
    return v

def init(args):
    if not args.confirm_zero_start:
        raise SystemExit('BLOCKED: add --confirm-zero-start after reviewing holdings and orders.')
    ROOT.mkdir(exist_ok=True)
    payload = {
        'schema_version': 1,
        'strategy_id': 'kiwoom_us_quant_001',
        'profile_alias': 'quant_bin',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'symbols': list(SYMBOLS),
        'budget_usd': str(BUDGET),
        'starting_strategy_fills_usd': '0.00',
        'confirmed_fills': [],
        'pending_orders': [],
        'broker_reconciliation': 'NOT_VERIFIED',
        'real_order_enabled': False,
        'note': 'Local strategy baseline only. Not proof of broker positions or fills.'
    }
    try:
        fd = os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f'BLOCKED: ledger already exists: {FILE}; never reset automatically.')
        return
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f'INITIALIZED_LOCAL_ONLY: {FILE}')
    print('Broker holdings/fills NOT verified. Execution BLOCKED. No broker calls or orders sent.')

def check(args):
    if not FILE.exists():
        print('BLOCKED: ledger missing; run init first.')
        return
    d = json.loads(FILE.read_text(encoding='utf-8'))
    if d.get('strategy_id') != 'kiwoom_us_quant_001' or d.get('profile_alias') != 'quant_bin' or d.get('symbols') != list(SYMBOLS) or money(d.get('budget_usd')) != BUDGET or d.get('real_order_enabled') is not False:
        print('BLOCKED: ledger config mismatch.')
        return
    filled = sum((money(x['amount_usd']) for x in d['confirmed_fills']), Decimal('0'))
    reserved = sum((money(x['reserved_usd']) for x in d['pending_orders']), Decimal('0'))
    left = BUDGET - filled - reserved
    print(f'Strategy recorded fills: ${filled:.2f}')
    print(f'Pending reserved amount: ${reserved:.2f}')
    print(f'Uncommitted budget (local estimate): ${left:.2f}')
    if left < 0:
        print('BLOCKED: ledger exceeds budget.')
    else:
        print('REVIEW_ONLY: local ledger arithmetic valid.')
    print('Broker reconciliation NOT VERIFIED; execution BLOCKED. No broker calls or orders sent.')

def simulate(args):
    spent, reserved = money(args.filled_usd), money(args.reserved_usd)
    left = BUDGET - spent - reserved
    print(f'SIMULATION_ONLY: filled=${spent:.2f}, reserved=${reserved:.2f}, remaining=${left:.2f}')
    print('BLOCKED: over budget.' if left < 0 else 'WITHIN_BUDGET (simulation only).')
    print('No ledger changes; no broker calls or orders sent.')

p = argparse.ArgumentParser(description=__doc__)
s = p.add_subparsers(dest='action', required=True)
a = s.add_parser('init'); a.add_argument('--confirm-zero-start', action='store_true'); a.set_defaults(func=init)
a = s.add_parser('check'); a.set_defaults(func=check)
a = s.add_parser('simulate'); a.add_argument('--filled-usd', required=True); a.add_argument('--reserved-usd', required=True); a.set_defaults(func=simulate)
args = p.parse_args()
args.func(args)
