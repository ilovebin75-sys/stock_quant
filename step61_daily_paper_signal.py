#!/usr/bin/env python3
"""STEP61: Offline daily paper decision. Never contacts broker or sends orders."""
import argparse
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

SYMS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.450')}
START = {'TSLA': 1, 'NVDA': 3, 'QQQ': 1}
CAP = Decimal('0.45')
FEE = Decimal('0.001')
START_CASH = Decimal('1293.69')
OUT = Path('step23_kiwoom_results/step61_daily_paper_signal.json')

def money(x):
    return x.quantize(Decimal('0.01'))

def score(shares, prices):
    gross = sum(prices[s] * shares[s] for s in SYMS)
    if gross <= 0:
        return Decimal('999')
    return sum((prices[s] * shares[s] / gross - TARGET[s]) ** 2 for s in SYMS)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['simulate'])
    for s in SYMS:
        p.add_argument('--' + s.lower(), required=True, help='Manually supplied indicative USD price')
    p.add_argument('--new-cash', default='0', help='Additional hypothetical USD cash (default 0)')
    p.add_argument('--assume-step58-paper-filled', action='store_true', required=True,
                   help='Explicitly acknowledge simulated, NOT real, starting holdings')
    args = p.parse_args()
    try:
        prices = {s: Decimal(getattr(args, s.lower())) for s in SYMS}
        new_cash = Decimal(args.new_cash)
    except InvalidOperation:
        p.error('All prices and cash must be valid decimal numbers')
    if any(not v.is_finite() or v <= 0 for v in prices.values()):
        p.error('All prices must be positive and finite')
    if not new_cash.is_finite() or new_cash < 0:
        p.error('--new-cash must be finite and nonnegative')
    cash = START_CASH + new_cash
    best = START.copy()
    best_add = {s: 0 for s in SYMS}
    best_cost = Decimal('0')
    best_score = score(best, prices)
    # Exhaustively enumerate all feasible buy-only integer-share combinations.
    max_add = {s: int(cash / (prices[s] * (1 + FEE))) for s in SYMS}
    combinations = 1
    for s in SYMS:
        combinations *= (max_add[s] + 1)
    if combinations > 1_000_000:
        p.error('Search space too large; reduce hypothetical cash or use higher prices')
    for a in range(max_add['TSLA'] + 1):
        for b in range(max_add['NVDA'] + 1):
            for c in range(max_add['QQQ'] + 1):
                adds = dict(zip(SYMS, (a, b, c)))
                if not any(adds.values()):
                    continue
                cost = money(sum(prices[s] * adds[s] for s in SYMS) * (1 + FEE))
                if cost > cash:
                    continue
                sh = {s: START[s] + adds[s] for s in SYMS}
                gross = sum(prices[s] * sh[s] for s in SYMS)
                if any(prices[s] * sh[s] / gross > CAP for s in SYMS):
                    continue
                candidate = score(sh, prices)
                # Strict improvement only. Equal scores retain cash.
                if candidate < best_score - Decimal('0.000000000001'):
                    best, best_add, best_cost, best_score = sh, adds, cost, candidate
    gross = sum(prices[s] * best[s] for s in SYMS)
    remaining = money(cash - best_cost)
    result = {
        'status': 'PAPER_ONLY_BLOCKED',
        'decision': 'PAPER_BUY_SIGNAL' if any(best_add.values()) else 'HOLD_CASH_NO_IMPROVEMENT',
        'as_of_ny': datetime.now(ZoneInfo('America/New_York')).isoformat(),
        'assumption': 'STEP58_PAPER_FILLED_HYPOTHETICALLY_NOT_REAL',
        'price_source': 'USER_INPUT_INDICATIVE_FRESHNESS_UNVERIFIED',
        'strategy_start_ny': '2026-11-03',
        'target_weights_pct': {s: float(TARGET[s] * 100) for s in SYMS},
        'starting_paper_shares': START,
        'starting_paper_cash_usd': str(START_CASH),
        'new_hypothetical_cash_usd': str(new_cash),
        'indicative_prices_usd': {s: str(prices[s]) for s in SYMS},
        'additional_paper_buy_shares': best_add,
        'post_paper_shares': best,
        'post_paper_invested_weights_pct': {s: round(float(prices[s] * best[s] / gross * 100), 2) for s in SYMS},
        'estimated_additional_cost_usd': str(best_cost),
        'cash_carried_forward_usd': str(remaining),
        'broker_reconciliation': 'UNVERIFIED',
        'actual_orders_sent': False,
        'execution_approved': False,
        'warning': 'Each run is an independent scenario from STEP58, not a persistent ledger. Do not compound results across runs.'
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('STEP61: PAPER_ONLY_BLOCKED (DAILY OFFLINE SIGNAL)')
    print('Decision:', result['decision'])
    print('Additional hypothetical buys:', best_add)
    print('Post-paper shares:', best)
    print('Estimated additional cost (USD):', best_cost)
    print('Cash carried forward (USD):', remaining)
    print('Quote freshness: UNVERIFIED; broker reconciliation: UNVERIFIED')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
