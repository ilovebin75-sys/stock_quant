#!/usr/bin/env python3
"""STEP50: offline, buy-only, non-executable paper order proposal. No broker/API calls."""
import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path

TARGETS = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.45')}
CAP = Decimal('3000')
MAX_WEIGHT = Decimal('0.45')
FEE_RATE = Decimal('0.001')

def money(x):
    return x.quantize(Decimal('0.01'), rounding=ROUND_UP)

def positive_price(s):
    try:
        x = Decimal(s)
        if not x.is_finite() or x <= 0:
            raise ValueError()
        return x
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError('Enter a positive finite USD price')

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['plan'])
    p.add_argument('--tsla', type=positive_price, required=True, help='Indicative TSLA price in USD')
    p.add_argument('--nvda', type=positive_price, required=True, help='Indicative NVDA price in USD')
    p.add_argument('--qqq', type=positive_price, required=True, help='Indicative QQQ price in USD')
    p.add_argument('--budget', type=positive_price, default=CAP, help='Paper budget, max 3000 USD')
    p.add_argument('--output', default='step23_kiwoom_results/step50_paper_order_plan.json')
    a = p.parse_args()
    if a.budget > CAP:
        p.error('Strategy budget must not exceed $3000')
    prices = {'TSLA': a.tsla, 'NVDA': a.nvda, 'QQQ': a.qqq}
    # Enumerate modest integer share combinations. This is a PAPER optimization only.
    limits = {t: min(100, int(a.budget / prices[t])) for t in TARGETS}
    best = None
    for tsla in range(limits['TSLA'] + 1):
        for nvda in range(limits['NVDA'] + 1):
            for qqq in range(limits['QQQ'] + 1):
                qty = {'TSLA': tsla, 'NVDA': nvda, 'QQQ': qqq}
                gross = sum((prices[t] * qty[t] for t in TARGETS), Decimal(0))
                if gross == 0:
                    continue
                fee = money(gross * FEE_RATE)
                total = money(gross) + fee
                if total > a.budget:
                    continue
                weights = {t: (prices[t] * qty[t] / gross) for t in TARGETS}
                if any(w > MAX_WEIGHT for w in weights.values()):
                    continue
                # Favor target allocation, then invested value.
                error = sum((weights[t] - TARGETS[t]) ** 2 for t in TARGETS)
                score = (error, -gross)
                if best is None or score < best[0]:
                    best = (score, qty, gross, fee, total, weights)
    report = {
        'step': 50,
        'status': 'PAPER_ONLY_BLOCKED',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'strategy_start_ny': '2026-11-03',
        'strategy_cap_usd': str(CAP),
        'paper_budget_usd': str(a.budget),
        'price_source': 'USER_ENTERED_INDICATIVE_NOT_LIVE_VERIFIED',
        'prices_usd': {t: str(prices[t]) for t in TARGETS},
        'target_weights': {t: str(TARGETS[t]) for t in TARGETS},
        'fee_assumption': '0.1% of gross, rounded up; excludes FX/slippage/other fees',
        'baseline_reconciliation': 'NOT_VERIFIED',
        'open_orders': 'NOT_RECHECKED',
        'order_submission': 'DISABLED_NO_BROKER_CALLS',
    }
    if best is None:
        report['proposal'] = None
        print('STEP50: NO FEASIBLE PAPER PORTFOLIO; BLOCKED')
    else:
        _, qty, gross, fee, total, weights = best
        report['proposal'] = {
            'shares': qty,
            'gross_usd': str(money(gross)),
            'estimated_fee_usd': str(fee),
            'estimated_total_usd': str(total),
            'paper_budget_remaining_usd': str(a.budget - total),
            'actual_weights_pct': {t: str((weights[t] * 100).quantize(Decimal('0.01'))) for t in TARGETS},
        }
        print('STEP50: PAPER_ONLY_BLOCKED (NOT AN EXECUTABLE ORDER)')
        for t in TARGETS:
            print(f'{t}: indicative ${prices[t]}, paper shares {qty[t]}, gross weight {weights[t]*100:.2f}%')
        print(f'Paper total (estimated fees): ${total}; budget remaining: ${a.budget-total}')
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('Status:', out)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
