#!/usr/bin/env python3
"""STEP58: offline, buy-only target-weight-first paper strategy. NEVER sends orders."""
import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from itertools import product
from pathlib import Path

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.450')}
BUDGET = Decimal('3000')
FEE_RATE = Decimal('0.001')
MAX_WEIGHT = Decimal('0.45')
OUT = Path('step23_kiwoom_results/step58_target_weight_paper_plan.json')

def money(x):
    return x.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def run(args):
    prices = {s: Decimal(str(getattr(args, s.lower()))) for s in SYMBOLS}
    if any(not p.is_finite() or p <= 0 for p in prices.values()):
        raise ValueError('Prices must be finite positive numbers')
    # The whole-share optimization is over the actual investment, not the entire budget.
    # Enforce <=45% gross allocation for each stock and at least one share per symbol.
    bounds = [min(5000, int(BUDGET / prices[s])) for s in SYMBOLS]
    if math.prod(bounds) > 2_000_000:
        raise ValueError('Search space too large; raise price floor or optimize separately')
    candidates = []
    for quantities in product(*(range(1, n + 1) for n in bounds)):
        gross = sum(prices[s] * q for s, q in zip(SYMBOLS, quantities))
        fees = money(gross * FEE_RATE)
        total = money(gross + fees)
        if total > BUDGET:
            continue
        weights = {s: prices[s] * q / gross for s, q in zip(SYMBOLS, quantities)}
        if any(w > MAX_WEIGHT for w in weights.values()):
            continue
        error = sum((weights[s] - TARGET[s]) ** 2 for s in SYMBOLS)
        candidates.append((error, -gross, quantities, gross, fees, total, weights))
    if not candidates:
        result = {'status': 'BLOCKED_NO_FEASIBLE_PAPER_ALLOCATION', 'reason': 'No all-positive integer-share allocation satisfies budget and 45% cap.'}
    else:
        error, _, quantities, gross, fees, total, weights = min(candidates, key=lambda x: (x[0], x[1]))
        result = {
            'status': 'PAPER_ONLY_BLOCKED',
            'method': 'TARGET_WEIGHT_FIRST',
            'target_weights_pct': {s: float(TARGET[s] * 100) for s in SYMBOLS},
            'reference_prices_usd': {s: str(prices[s]) for s in SYMBOLS},
            'shares': dict(zip(SYMBOLS, quantities)),
            'gross_weights_pct': {s: round(float(weights[s] * 100), 2) for s in SYMBOLS},
            'gross_usd': str(money(gross)),
            'estimated_fee_usd': str(fees),
            'estimated_total_usd': str(total),
            'budget_usd': str(BUDGET),
            'budget_remaining_usd': str(money(BUDGET - total)),
            'budget_utilization_pct': round(float(total / BUDGET * 100), 2),
            'weight_error_squared': str(error),
            'unused_cash_policy': 'CARRY_FORWARD_NO_FORCED_BUY',
            'constraints': {'buy_only': True, 'integer_shares': True, 'per_symbol_max_gross_weight_pct': 45, 'estimated_fee_rate': '0.001'},
        }
    result.update({
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'strategy_start_ny': '2026-11-03',
        'price_freshness': 'UNVERIFIED_INDICATIVE_ONLY',
        'broker_reconciliation': 'UNVERIFIED',
        'real_orders_enabled': False,
        'broker_api_called': False,
        'execution_approved': False,
    })
    fingerprint_data = json.dumps({k: v for k, v in result.items() if k not in ('generated_at_utc', 'fingerprint')}, sort_keys=True)
    result['fingerprint'] = hashlib.sha256(fingerprint_data.encode()).hexdigest()[:16]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STEP58:', result['status'], '(OFFLINE TARGET-WEIGHT-FIRST PAPER STRATEGY)')
    if 'shares' in result:
        print('Shares:', result['shares'])
        print('Gross weights (%):', result['gross_weights_pct'])
        print('Estimated total (USD):', result['estimated_total_usd'])
        print('Budget remaining (USD):', result['budget_remaining_usd'])
        print('Budget utilization (%):', result['budget_utilization_pct'])
        print('Unused cash: CARRY_FORWARD_NO_FORCED_BUY')
    else:
        print(result['reason'])
    print('Quote freshness: UNVERIFIED; broker reconciliation: UNVERIFIED')
    print('Fingerprint:', result['fingerprint'])
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan', help='Offline paper allocation, no broker API')
    for symbol in SYMBOLS:
        p.add_argument('--' + symbol.lower(), required=True, type=Decimal, help=f'{symbol} indicative USD price')
    args = parser.parse_args()
    run(args)

if __name__ == '__main__':
    main()
