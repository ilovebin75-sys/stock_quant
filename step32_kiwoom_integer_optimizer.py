#!/usr/bin/env python3
"""STEP32: offline integer-share optimization from STEP31 paper preview.
NO BROKER/API CALLS, NO ORDERS. Optimize tracking of target DOLLAR allocations
under whole shares, estimated fees, $3000 budget, and 45% invested-weight cap.
"""
import argparse
import json
import os
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_UP
from itertools import product
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
SOURCE = ROOT / 'step31_paper_preview_redacted.json'
LEDGER = ROOT / 'strategy_001_ledger.json'
OUTPUT = ROOT / 'step32_integer_optimized_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = Decimal('3000.00')
CAP = Decimal('0.45')
CENT = Decimal('0.01')

def dec(v):
    x = Decimal(str(v))
    if not x.is_finite():
        raise ValueError('nonfinite numeric value')
    return x

def write(status, reason, rows=None, details=None):
    ROOT.mkdir(exist_ok=True)
    payload = {'step': 32, 'status': status, 'reason': reason,
               'checked_utc': datetime.now(timezone.utc).isoformat(),
               'symbols': list(SYMBOLS), 'budget_usd': str(BUDGET),
               'execution_approved': False, 'real_orders_enabled': False,
               'broker_calls_made': False, 'rows': rows or [], 'details': details or {}}
    tmp = OUTPUT.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUTPUT)
    print('STEP32:', status)
    print(reason)
    for r in rows or []:
        print(f"{r['ticker']}: target {r['target_weight_pct']}%, shares {r['paper_shares']}, "
              f"gross ${r['gross_usd']}, estimated fee ${r['fee_usd']}, "
              f"actual invested weight {r['actual_invested_weight_pct']}%")
    if details and 'estimated_total_usd' in details:
        print('Estimated total including fees: $' + details['estimated_total_usd'])
        print('Remaining budget (estimate): $' + details['remaining_budget_usd'])
        print('STEP31 baseline estimated total: $' + details['step31_baseline_total_usd'])
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker calls or orders sent.')

def main(args):
    try:
        src = json.loads(SOURCE.read_text(encoding='utf-8'))
        ledger = json.loads(LEDGER.read_text(encoding='utf-8'))
        stamp = datetime.fromisoformat(src['checked_utc'])
        age = datetime.now(timezone.utc) - stamp
        if stamp.tzinfo is None or not timedelta(0) <= age <= timedelta(hours=args.max_age_hours):
            raise ValueError('STEP31 preview expired; rerun STEP31 during market hours')
        if (src.get('status') != 'REVIEW_ONLY' or src.get('execution_approved') is not False
            or src.get('budget_usd') != str(BUDGET) or src.get('symbols') != list(SYMBOLS)):
            raise ValueError('STEP31 status/config invalid')
        if (ledger.get('schema_version') != 1 or ledger.get('strategy_id') != 'kiwoom_us_quant_001'
            or ledger.get('profile_alias') != 'quant_bin' or ledger.get('symbols') != list(SYMBOLS)
            or dec(ledger.get('budget_usd')) != BUDGET or ledger.get('real_order_enabled') is not False
            or ledger.get('broker_reconciliation') != 'NOT_VERIFIED'
            or ledger.get('confirmed_fills') != [] or ledger.get('pending_orders') != []):
            raise ValueError('local ledger not zero-start or incompatible')
        data = {r['ticker']: r for r in src['rows']}
        if set(data) != set(SYMBOLS) or len(src['rows']) != 3:
            raise ValueError('STEP31 rows invalid')
        asks = [dec(data[s]['ask_usd']) for s in SYMBOLS]
        weights = [dec(data[s]['target_weight_pct']) / 100 for s in SYMBOLS]
        fee_rate = dec(src['details']['fee_rate_assumption'])
        if any(p <= 0 for p in asks) or any(w <= 0 or w > CAP for w in weights):
            raise ValueError('invalid price/weight')
        if abs(sum(weights) - 1) > Decimal('0.001') or not Decimal(0) <= fee_rate <= Decimal('0.05'):
            raise ValueError('weights/fees inconsistent')
        baseline_total = dec(src['details']['estimated_total_with_fee_usd'])
        if baseline_total > BUDGET or baseline_total < 0:
            raise ValueError('invalid STEP31 baseline total')
    except (OSError, ValueError, TypeError, KeyError, InvalidOperation, json.JSONDecodeError) as e:
        return write('BLOCKED', 'Local STEP31 preview or strategy ledger invalid: ' + str(e)[:140])

    # Keep enumeration small and exact; use prices as indicative only.
    bounds = [min(100, int(BUDGET / p)) for p in asks]
    best = None
    best_key = None
    for counts in product(*(range(n + 1) for n in bounds)):
        if not all(counts):
            continue  # require exposure to each of the three assets
        gross = [asks[i] * counts[i] for i in range(3)]
        gross_total = sum(gross)
        fees = [(x * fee_rate).quantize(CENT, rounding=ROUND_UP) for x in gross]
        total = gross_total + sum(fees)
        if total > BUDGET or gross_total <= 0:
            continue
        # Enforce max 45% of actually invested gross, not merely target allocations.
        if any(g > CAP * gross_total for g in gross):
            continue
        # Minimize absolute dollar deviation from the desired full-budget allocation;
        # this naturally penalizes large uninvested cash without forcing excessive purchases.
        loss = sum((gross[i] - BUDGET * weights[i]) ** 2 for i in range(3))
        key = (loss, BUDGET - total, counts)
        if best_key is None or key < best_key:
            best_key = key
            best = (counts, gross, fees, total, gross_total)
    if best is None:
        return write('BLOCKED', 'No whole-share portfolio satisfies budget, 45% invested-weight cap and all-three-held constraint.')
    counts, gross, fees, total, gross_total = best
    rows = []
    for i, ticker in enumerate(SYMBOLS):
        rows.append({'ticker': ticker, 'target_weight_pct': str((weights[i]*100).quantize(CENT)),
                     'indicative_ask_usd': str(asks[i]), 'paper_shares': counts[i],
                     'gross_usd': str(gross[i].quantize(CENT)), 'fee_usd': str(fees[i]),
                     'actual_invested_weight_pct': str((gross[i]/gross_total*100).quantize(CENT))})
    details = {'estimated_total_usd': str(total.quantize(CENT)),
               'estimated_gross_usd': str(gross_total.quantize(CENT)),
               'remaining_budget_usd': str((BUDGET-total).quantize(CENT)),
               'step31_baseline_total_usd': str(baseline_total.quantize(CENT)),
               'objective': 'minimize sum squared target dollar allocation deviations',
               'max_actual_invested_weight': str(CAP),
               'fee_rate_assumption': str(fee_rate),
               'quote_age_and_exchange_holidays_verified': False,
               'broker_cash_orders_fills_verified': False}
    write('REVIEW_ONLY', 'Offline integer-share paper optimization; input quotes indicative, NOT execution-ready.', rows, details)

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['check'])
    ap.add_argument('--max-age-hours', type=int, default=24)
    a = ap.parse_args()
    if not 1 <= a.max_age_hours <= 24:
        ap.error('--max-age-hours must be 1..24')
    main(a)
