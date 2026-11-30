#!/usr/bin/env python3
"""STEP57: offline, paper-only allocation comparison. Never calls broker or submits orders."""
import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
TARGET = (Decimal('0.257'), Decimal('0.293'), Decimal('0.450'))
LIMIT = Decimal('0.45')

def money(x):
    return x.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def main():
    p = argparse.ArgumentParser(description='Offline paper-only allocation comparison; no broker access.')
    p.add_argument('action', choices=['compare'])
    p.add_argument('--tsla', default='403.9600')
    p.add_argument('--nvda', default='205.7400')
    p.add_argument('--qqq', default='683.4299')
    p.add_argument('--budget', default='3000')
    p.add_argument('--fee-rate', default='0.001')
    args = p.parse_args()
    prices = tuple(Decimal(x) for x in (args.tsla, args.nvda, args.qqq))
    budget, fee_rate = Decimal(args.budget), Decimal(args.fee_rate)
    if any(not x.is_finite() or x <= 0 for x in prices) or not budget.is_finite() or budget <= 0 or not fee_rate.is_finite() or fee_rate < 0:
        p.error('prices and budget must be positive finite values; fee rate must be nonnegative')
    candidates = []
    for a in range(int(budget / prices[0]) + 1):
        for b in range(int(budget / prices[1]) + 1):
            for c in range(int(budget / prices[2]) + 1):
                if min(a,b,c) < 1:
                    continue
                amounts = tuple(prices[i]*n for i,n in enumerate((a,b,c)))
                gross = sum(amounts)
                fee = money(gross*fee_rate)
                total = gross+fee
                if total > budget or gross <= 0:
                    continue
                weights = tuple(x/gross for x in amounts)
                if any(x > LIMIT for x in weights):
                    continue
                error = sum((weights[i]-TARGET[i])**2 for i in range(3))
                candidates.append(((a,b,c), amounts, gross, fee, total, weights, error))
    if not candidates:
        print('STEP57: BLOCKED (NO VALID PAPER ALLOCATION)')
        return 2
    closeness = min(candidates, key=lambda x: (x[6], -x[4]))
    utilization = min(candidates, key=lambda x: (-x[4], x[6]))
    def pack(x):
        counts, amounts, gross, fee, total, weights, error = x
        return {
            'shares': dict(zip(SYMBOLS, counts)),
            'gross_usd': str(money(gross)),
            'estimated_fee_usd': str(fee),
            'total_usd': str(money(total)),
            'remaining_budget_usd': str(money(budget-total)),
            'gross_weights_pct': {s:round(float(w*100),2) for s,w in zip(SYMBOLS, weights)},
            'target_squared_error': round(float(error),9),
            'budget_utilization_pct': round(float(total/budget*100),2),
        }
    output = {
        'status':'PAPER_ONLY_BLOCKED',
        'generated_at_utc':datetime.now(timezone.utc).isoformat(),
        'prices_source':'USER_SUPPLIED_STEP56_INDICATIVE_NOT_FRESHNESS_VERIFIED',
        'price_usd':dict(zip(SYMBOLS, map(str,prices))),
        'budget_usd':str(budget),
        'fee_rate_assumption':str(fee_rate),
        'target_weights_pct':dict(zip(SYMBOLS,[25.7,29.3,45.0])),
        'per_symbol_gross_weight_cap_pct':45.0,
        'candidate_count':len(candidates),
        'target_weight_first':pack(closeness),
        'budget_utilization_first':pack(utilization),
        'quote_freshness':'UNVERIFIED',
        'broker_reconciliation':'UNVERIFIED',
        'execution_approved':False,
        'orders_sent':False,
    }
    path = Path('step23_kiwoom_results/step57_paper_allocation_comparison.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('STEP57: PAPER_ONLY_BLOCKED (OFFLINE ALLOCATION COMPARISON)')
    print('Quote freshness: UNVERIFIED; broker reconciliation: UNVERIFIED')
    for label,key in [('TARGET_WEIGHT_FIRST','target_weight_first'),('BUDGET_UTILIZATION_FIRST','budget_utilization_first')]:
        v=output[key]
        print(f'\n{label}')
        print('  shares:',v['shares'])
        print('  gross weights (%):',v['gross_weights_pct'])
        print('  estimated total (USD):',v['total_usd'])
        print('  budget remaining (USD):',v['remaining_budget_usd'])
        print('  budget utilization (%):',v['budget_utilization_pct'])
    print('\nStatus:',path)
    print('Execution NOT approved; NO broker orders sent.')
    return 0

if __name__=='__main__':
    raise SystemExit(main())
