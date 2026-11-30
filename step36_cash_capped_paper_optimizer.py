#!/usr/bin/env python3
"""STEP36: read-only USD cash capped integer-share PAPER optimization. No order APIs."""
import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, ROUND_UP
from itertools import product
from pathlib import Path

TICKERS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.45')}
# Explicit STEP32 reference prices, NOT live quotes.
REFERENCE = {'TSLA': Decimal('410.39'), 'NVDA': Decimal('209.73'), 'QQQ': Decimal('699.00')}
STRATEGY_LIMIT = Decimal('3000.00')
FEE_RATE = Decimal('0.001')  # assumption, not verified brokerage fee
CENT = Decimal('0.01')
OUT = Path('step23_kiwoom_results/step36_cash_capped_paper_redacted.json')

def money(x):
    return x.quantize(CENT, rounding=ROUND_UP)

def get_usd_cash(profile, timeout):
    cli = shutil.which('kiwoomcli')
    if not cli:
        raise RuntimeError('kiwoomcli not found on PATH')
    cmd = [cli, 'overseas', 'accounts', 'cash', '--profile', profile, '--format', 'json']
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        raise RuntimeError('cash CLI failed (no raw response printed)')
    try:
        obj = json.loads(result.stdout)
        if not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
            raise ValueError('cash API did not return success')
        rows = obj.get('result_list')
        if not isinstance(rows, list):
            raise ValueError('cash result_list missing')
        usd = [r for r in rows if isinstance(r, dict) and r.get('crnc_code') == 'USD']
        if len(usd) != 1:
            raise ValueError('USD cash row absent or ambiguous')
        value = Decimal(str(usd[0]['fc_ord_alowa']).replace(',', '').strip())
        if not value.is_finite() or value < 0:
            raise ValueError('invalid USD orderable cash')
        return value
    except (KeyError, TypeError, ValueError, ArithmeticError, json.JSONDecodeError) as exc:
        raise RuntimeError('cash response could not be safely interpreted') from exc

def optimize(prices, budget):
    maxima = [int(budget / prices[t]) for t in TICKERS]
    best = None
    for qty in product(*(range(n + 1) for n in maxima)):
        if not any(qty):
            continue
        gross_by = {t: prices[t] * q for t, q in zip(TICKERS, qty)}
        gross = sum(gross_by.values(), Decimal(0))
        fees = sum((money(v * FEE_RATE) for v in gross_by.values()), Decimal(0))
        total = gross + fees
        if total > budget:
            continue
        if any(v * 100 > gross * 45 for v in gross_by.values()):
            continue
        # Minimize deviation from target dollar allocation, then favor cash utilization.
        # This is a paper allocation objective, not a return forecast.
        error = sum((gross_by[t] - budget * TARGET[t]) ** 2 for t in TICKERS)
        key = (error, -total, qty)
        if best is None or key < best[0]:
            best = (key, qty, gross_by, gross, fees, total)
    return best

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true', required=True)
    parser.add_argument('--timeout', type=int, default=30)
    for t in TICKERS:
        parser.add_argument('--' + t.lower() + '-price', type=str, default=str(REFERENCE[t]),
                            help='indicative reference price; defaults to old STEP32 quote, NOT live')
    args = parser.parse_args()
    if not 5 <= args.timeout <= 120:
        parser.error('--timeout must be 5..120')
    result = {'step': 36, 'status': 'BLOCKED', 'checked_utc': datetime.now(timezone.utc).isoformat(),
              'execution_approved': False, 'real_orders_enabled': False,
              'strategy_limit_usd': str(STRATEGY_LIMIT), 'quote_freshness': 'NOT_VERIFIED',
              'open_orders': 'NOT_VERIFIED', 'historical_fills': 'NOT_VERIFIED',
              'broker_fees': 'ASSUMED_0.1_PERCENT', 'broker_orders_sent': False}
    try:
        prices = {t: Decimal(getattr(args, t.lower() + '_price')) for t in TICKERS}
        if any(not v.is_finite() or v <= 0 for v in prices.values()):
            raise RuntimeError('prices must be finite and positive')
        cash = get_usd_cash(args.profile, args.timeout)
        budget = min(cash, STRATEGY_LIMIT)
        result['cash_read'] = 'SUCCESS_USD_FC_ORD_ALOWA'
        result['usd_orderable_cash'] = str(cash)
        result['paper_budget_usd'] = str(budget)
        candidate = optimize(prices, budget)
        if candidate is None:
            raise RuntimeError('no integer-share combination meets 45% cap and cash budget')
        _, qty, gross_by, gross, fees, total = candidate
        result['status'] = 'REVIEW_ONLY'
        result['paper_rows'] = [{'ticker': t, 'reference_price_usd': str(prices[t]),
                                 'target_weight_pct': str(TARGET[t] * 100), 'paper_shares': q,
                                 'gross_usd': str(money(gross_by[t])),
                                 'actual_gross_weight_pct': str((gross_by[t] / gross * 100).quantize(Decimal('0.01')))}
                                for t, q in zip(TICKERS, qty)]
        result['paper_gross_usd'] = str(money(gross))
        result['fee_reserve_assumed_usd'] = str(fees)
        result['paper_total_usd'] = str(money(total))
        result['remaining_cash_estimate_usd'] = str((budget - total).quantize(CENT))
        result['notes'] = ['Prices are historical STEP32 reference values unless explicitly overridden.',
                           'No account holdings, pending orders, historical fills, or live quote freshness reconciliation.',
                           'Paper result is NOT an executable order instruction.']
    except (RuntimeError, subprocess.TimeoutExpired, OSError, ArithmeticError) as exc:
        result['block_reason'] = str(exc)[:120]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT)
    print('STEP36:', result['status'])
    print('USD cash read:', result.get('cash_read', 'BLOCKED'))
    if result['status'] == 'REVIEW_ONLY':
        print('Orderable USD:', result['usd_orderable_cash'], 'Paper budget:', result['paper_budget_usd'])
        for row in result['paper_rows']:
            print(f"{row['ticker']}: target {row['target_weight_pct']}%, paper shares {row['paper_shares']}, gross ${row['gross_usd']}, actual weight {row['actual_gross_weight_pct']}%")
        print('Paper total including assumed fees: $' + result['paper_total_usd'])
        print('Remaining cash (estimate): $' + result['remaining_cash_estimate_usd'])
    else:
        print('Reason:', result.get('block_reason', 'unknown'))
    print('UNVERIFIED: quote freshness, holdings, open orders, historical fills, actual fees.')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
