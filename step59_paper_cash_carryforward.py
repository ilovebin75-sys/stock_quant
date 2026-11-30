#!/usr/bin/env python3
"""STEP59: Offline hypothetical fill + cash carry-forward simulation. NEVER sends orders."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.450')}
MAX_WEIGHT = Decimal('0.45')
FEE_RATE = Decimal('0.001')
START_BUDGET = Decimal('3000')
BASE_SHARES = {'TSLA': 1, 'NVDA': 3, 'QQQ': 1}
BASE_PRICES = {'TSLA': Decimal('403.9600'), 'NVDA': Decimal('205.7400'), 'QQQ': Decimal('683.4299')}
CENT = Decimal('0.01')

def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)

def metrics(shares, prices):
    gross = sum((prices[s] * shares[s] for s in SYMBOLS), Decimal(0))
    if gross <= 0:
        return None
    weights = {s: (prices[s] * shares[s]) / gross for s in SYMBOLS}
    error = sum((weights[s] - TARGET[s]) ** 2 for s in SYMBOLS)
    return gross, weights, error

def main():
    p = argparse.ArgumentParser(description='STEP59 offline paper cash carry-forward, NO broker/API/orders')
    p.add_argument('command', choices=['simulate'])
    p.add_argument('--assume-step58-paper-filled', action='store_true', help='Explicit hypothetical fill assumption, NOT actual broker fills')
    p.add_argument('--tsla', type=Decimal, default=BASE_PRICES['TSLA'])
    p.add_argument('--nvda', type=Decimal, default=BASE_PRICES['NVDA'])
    p.add_argument('--qqq', type=Decimal, default=BASE_PRICES['QQQ'])
    p.add_argument('--new-cash', type=Decimal, default=Decimal('0'), help='Hypothetical additional USD contribution')
    args = p.parse_args()
    if not args.assume_step58_paper_filled:
        p.error('Must explicitly set --assume-step58-paper-filled; this is only a hypothetical scenario')
    prices = {'TSLA': args.tsla, 'NVDA': args.nvda, 'QQQ': args.qqq}
    if any(v <= 0 or not v.is_finite() for v in prices.values()):
        p.error('All prices must be positive finite numbers')
    if not args.new_cash.is_finite() or args.new_cash < 0:
        p.error('--new-cash must be nonnegative')
    base_gross = sum((BASE_PRICES[s] * BASE_SHARES[s] for s in SYMBOLS), Decimal(0))
    base_fee = cents(base_gross * FEE_RATE)
    base_total = cents(base_gross + base_fee)
    cash = cents(START_BUDGET - base_total + args.new_cash)
    if cash < 0:
        p.error('Negative hypothetical cash')
    baseline = metrics(BASE_SHARES, prices)
    best = (baseline[2], Decimal(0), (0, 0, 0), Decimal(0), Decimal(0))
    # Search all feasible integer buys, with hard cap and objective strictly better than doing nothing.
    # Cash is NOT force-invested; on equal weight error, choose the smaller purchase.
    limits = {s: min(1000, int(cash / prices[s])) for s in SYMBOLS}
    for t in range(limits['TSLA'] + 1):
        for n in range(limits['NVDA'] + 1):
            partial = prices['TSLA'] * t + prices['NVDA'] * n
            if partial > cash:
                break
            for q in range(limits['QQQ'] + 1):
                gross_buy = partial + prices['QQQ'] * q
                fee = cents(gross_buy * FEE_RATE)
                total_buy = cents(gross_buy + fee)
                if total_buy > cash:
                    break
                shares = {'TSLA': BASE_SHARES['TSLA'] + t, 'NVDA': BASE_SHARES['NVDA'] + n, 'QQQ': BASE_SHARES['QQQ'] + q}
                result = metrics(shares, prices)
                if any(w > MAX_WEIGHT for w in result[1].values()):
                    continue
                candidate = (result[2], total_buy, (t, n, q), gross_buy, fee)
                if (candidate[0], candidate[1]) < (best[0], best[1]):
                    best = candidate
    buys = dict(zip(SYMBOLS, best[2]))
    after = {s: BASE_SHARES[s] + buys[s] for s in SYMBOLS}
    final = metrics(after, prices)
    output = {
        'status': 'PAPER_ONLY_BLOCKED', 'orders_sent': False,
        'hypothesis': 'STEP58_PAPER_SHARES_ASSUMED_FILLED_NOT_BROKER_VERIFIED',
        'quote_freshness': 'UNVERIFIED_USER_INDICATIVE_ONLY',
        'broker_reconciliation': 'UNVERIFIED',
        'base_paper_shares': BASE_SHARES,
        'base_paper_total_usd': str(base_total),
        'base_paper_remaining_usd': str(cents(START_BUDGET - base_total)),
        'hypothetical_new_cash_usd': str(cents(args.new_cash)),
        'available_hypothetical_cash_usd': str(cash),
        'new_prices_usd': {s: str(prices[s]) for s in SYMBOLS},
        'additional_paper_buy_shares': buys,
        'post_paper_shares': after,
        'additional_estimated_cost_usd': str(best[1]),
        'cash_carried_forward_usd': str(cents(cash - best[1])),
        'post_paper_gross_weights_pct': {s: float((final[1][s] * 100).quantize(Decimal('0.01'))) for s in SYMBOLS},
        'objective': 'MIN_SQUARED_TARGET_WEIGHT_ERROR_THEN_MIN_SPEND_NO_FORCED_BUY',
        'target_weights_pct': {s: float(TARGET[s] * 100) for s in SYMBOLS},
        'fee_assumption': '0.1% of additional gross purchase, rounded to cents',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
    }
    digest = hashlib.sha256(json.dumps({k:v for k,v in output.items() if k != 'created_at_utc'}, sort_keys=True).encode()).hexdigest()[:16]
    output['paper_fingerprint'] = digest
    dest = Path('step23_kiwoom_results/step59_paper_cash_carryforward.json')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STEP59: PAPER_ONLY_BLOCKED (HYPOTHETICAL FILL AND CASH CARRY-FORWARD)')
    print('STEP58 hypothetical shares:', BASE_SHARES)
    print('Additional hypothetical buy shares:', buys)
    print('Post-paper shares:', after)
    print('Estimated additional cost (USD):', best[1])
    print('Cash carried forward (USD):', output['cash_carried_forward_usd'])
    print('Post-paper gross weights (%):', output['post_paper_gross_weights_pct'])
    print('Quote freshness: UNVERIFIED; broker reconciliation: UNVERIFIED')
    print('Status:', dest)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
