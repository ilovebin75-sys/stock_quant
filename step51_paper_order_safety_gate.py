#!/usr/bin/env python3
"""STEP51 offline paper-order safety gate. NEVER places orders or approves execution."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
TARGETS = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.45')}
CAP = Decimal('3000')

def dec(value):
    try:
        d = Decimal(str(value))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def read(path):
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check'])
    parser.add_argument('--plan', type=Path, default=ROOT / 'step50_paper_order_plan.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'step51_paper_safety_gate_redacted.json')
    args = parser.parse_args()
    plan = read(args.plan)
    checks = {}
    checks['plan_json'] = 'PASS' if plan else 'FAIL'
    checks['strategy_start'] = 'PASS' if plan and plan.get('strategy_start_ny') == '2026-11-03' else 'FAIL'
    checks['paper_only'] = 'PASS' if plan and plan.get('status') == 'PAPER_ONLY_BLOCKED' and plan.get('order_submission') == 'DISABLED_NO_BROKER_CALLS' else 'FAIL'
    checks['price_freshness'] = 'UNVERIFIED_USER_INDICATIVE_ONLY'
    checks['broker_holdings_baseline'] = 'UNVERIFIED'
    checks['historical_fills'] = 'UNVERIFIED'
    checks['open_orders_now'] = 'NOT_RECHECKED'
    checks['available_cash_now'] = 'NOT_RECHECKED'
    checks['broker_order_duplicates'] = 'UNVERIFIED'
    checks['actual_fees'] = 'UNVERIFIED'
    proposal = plan.get('proposal') if plan else None
    qty = proposal.get('shares') if isinstance(proposal, dict) else None
    prices = plan.get('prices_usd') if plan else None
    valid_qty = isinstance(qty, dict) and set(qty) == set(SYMBOLS) and all(type(qty[s]) is int and 0 <= qty[s] <= 100 for s in SYMBOLS)
    valid_prices = isinstance(prices, dict) and set(prices) == set(SYMBOLS) and all(dec(prices[s]) is not None and dec(prices[s]) > 0 for s in SYMBOLS)
    checks['buy_only_integer_shares'] = 'PASS' if valid_qty else 'FAIL'
    checks['prices_positive'] = 'PASS' if valid_prices else 'FAIL'
    gross = sum((dec(prices[s]) * qty[s] for s in SYMBOLS), Decimal('0')) if valid_qty and valid_prices else None
    total = dec(proposal.get('estimated_total_usd')) if isinstance(proposal, dict) else None
    fee = dec(proposal.get('estimated_fee_usd')) if isinstance(proposal, dict) else None
    budget = dec(plan.get('paper_budget_usd')) if plan else None
    checks['cap_and_fee_math'] = ('PASS' if gross is not None and total is not None and fee is not None and budget is not None and Decimal('0') < budget <= CAP and fee >= 0 and gross + fee <= total and total <= budget and total - gross - fee < Decimal('0.02') else 'FAIL')
    checks['per_symbol_max_45pct'] = ('PASS' if gross is not None and gross > 0 and all((dec(prices[s]) * qty[s] / gross) <= Decimal('0.45') for s in SYMBOLS) else 'FAIL')
    fingerprint = None
    if valid_qty and valid_prices:
        canonical = json.dumps({'start': '2026-11-03', 'qty': qty, 'prices': {s: str(dec(prices[s])) for s in SYMBOLS}}, sort_keys=True)
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    result = {'step': 51, 'status': 'BLOCKED_PAPER_SAFETY_REVIEW_ONLY', 'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'checks': checks, 'paper_fingerprint': fingerprint, 'fingerprint_note': 'Local proposal identifier only; NOT broker duplicate-order protection', 'broker_calls': 0, 'strategy_ledger_modified': False, 'execution_approved': False, 'orders_sent': 0}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('STEP51: BLOCKED (PAPER ORDER SAFETY REVIEW ONLY)')
    for k, v in checks.items():
        print(f'{k}: {v}')
    print('paper_fingerprint:', fingerprint or 'NONE')
    print('Status:', args.output)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
