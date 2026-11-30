#!/usr/bin/env python3
"""STEP83: offline fee-input and order-budget diagnostic. NEVER submits orders."""
import argparse
import json
from decimal import Decimal, InvalidOperation
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

OUT = Path('step23_kiwoom_results/step83_fee_readiness_redacted.json')
BUDGET = Decimal('3000')
# Historical candidate quantities only. NOT approved live orders.
CANDIDATES = {'TSLA': 1, 'NVDA': 3, 'QQQ': 1}

def decimal_nonnegative(value, label):
    try:
        d = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError(f'{label}: invalid decimal')
    if not d.is_finite() or d < 0:
        raise ValueError(f'{label}: must be finite and nonnegative')
    return d

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fee-percent', help='Actual buy-side fee rate as percent, e.g. 0.25 for 0.25%%')
    p.add_argument('--min-fee-usd', default='0', help='Minimum fee per order in USD, if confirmed')
    p.add_argument('--fee-source', help='Where rate was verified, e.g. broker app fee screen')
    p.add_argument('--fee-confirmed', action='store_true', help='User attests fee information verified with broker')
    p.add_argument('--ask-tsla', help='Fresh ASK, informational only')
    p.add_argument('--ask-nvda', help='Fresh ASK, informational only')
    p.add_argument('--ask-qqq', help='Fresh ASK, informational only')
    args = p.parse_args()
    now = datetime.now(ZoneInfo('America/New_York')).isoformat()
    errors = []
    fee = None
    min_fee = None
    try:
        if args.fee_percent is not None:
            fee = decimal_nonnegative(args.fee_percent, 'fee-percent')
            if fee > 10: errors.append('FEE_RATE_IMPLAUSIBLE')
        if args.min_fee_usd is not None:
            min_fee = decimal_nonnegative(args.min_fee_usd, 'min-fee-usd')
    except ValueError as exc:
        errors.append(str(exc))
    fee_verified = bool(args.fee_confirmed and args.fee_source and fee is not None and not errors)
    asks = {'TSLA': args.ask_tsla, 'NVDA': args.ask_nvda, 'QQQ': args.ask_qqq}
    quote_values = {}
    for sym, raw in asks.items():
        if raw is not None:
            try:
                val = decimal_nonnegative(raw, f'ask-{sym.lower()}')
                if val <= 0: errors.append(f'{sym}_PRICE_ZERO')
                else: quote_values[sym] = val
            except ValueError as exc:
                errors.append(str(exc))
    cost = None
    if len(quote_values) == 3 and fee is not None and min_fee is not None and not errors:
        principal = sum((quote_values[s] * CANDIDATES[s] for s in CANDIDATES), Decimal(0))
        fees = sum((max(quote_values[s] * CANDIDATES[s] * fee / Decimal(100), min_fee) for s in CANDIDATES), Decimal(0))
        cost = {'principal_usd': str(principal), 'estimated_buy_fees_usd': str(fees),
                'estimated_total_usd': str(principal + fees), 'within_strategy_budget': principal + fees <= BUDGET,
                'warning': 'Manually entered prices are NOT validated live quotes; fees may omit taxes/FX/other charges.'}
    result = {
        'step': 'STEP83', 'new_york_checked': now, 'strategy_budget_usd': str(BUDGET),
        'historical_candidate_quantities_not_live_orders': CANDIDATES,
        'fee_percent': str(fee) if fee is not None else None,
        'minimum_fee_usd': str(min_fee) if min_fee is not None else None,
        'fee_source_provided': bool(args.fee_source), 'fee_user_attested': bool(args.fee_confirmed),
        'fee_input_documented': fee_verified,
        'cost_preview': cost, 'errors': errors,
        'gates': {
            'fee_input_documented': 'PASS_USER_ATTESTED' if fee_verified else 'BLOCKED',
            'broker_fee_independently_verified': 'BLOCKED',
            'historical_reconciliation': 'BLOCKED',
            'broker_linked_duplicate_guard': 'BLOCKED',
            'live_quote_freshness': 'BLOCKED',
            'explicit_order_approval': 'BLOCKED',
            'real_order_execution': 'BLOCKED'
        },
        'broker_api_calls': 0, 'orders_sent': 0
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print('STEP83: OFFLINE FEE READINESS — ORDER EXECUTION BLOCKED')
    print('NY:', now)
    print('Fee input documented:', fee_verified)
    print('Fee rate (%):', result['fee_percent'], '| minimum per order ($):', result['minimum_fee_usd'])
    print('Candidate quantities (historical only):', CANDIDATES)
    print('Cost preview:', json.dumps(cost, ensure_ascii=False))
    print('Errors:', errors)
    for k, v in result['gates'].items(): print('GATE', k, ':', v)
    print('Status:', OUT)
    print('NO BROKER CALLS. NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')

if __name__ == '__main__':
    main()
