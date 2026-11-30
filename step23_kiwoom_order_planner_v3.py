#!/usr/bin/env python3
"""STEP 23 v3: Kiwoom real-account READ-ONLY, buy-only $3,000 sleeve planner.

No broker order submission code. Existing holdings (including TSLA/NVDA/QQQ)
are never sold, liquidated, or used to fund the plan. Planning budget is
limited to both the explicit sleeve cap and verified USD orderable cash.
"""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import pandas as pd

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
OUT = Path('step23_kiwoom_results')
NO_ORDERS_CODE = '571758'


def cli(kind, profile, timeout):
    p = subprocess.run(['kiwoomcli', 'overseas', 'accounts', kind,
                        '--profile', profile, '--format', 'json'],
                       capture_output=True, text=True, timeout=timeout, check=False)
    if p.returncode:
        message = p.stderr + p.stdout
        if kind == 'open-orders' and re.search(r'(?<!\d)571758(?!\d)', message) and '미체결내역이 없습니다' in message:
            return [], 'confirmed_no_open_orders'
        raise RuntimeError(f'{kind}: API/CLI error exit={p.returncode}; check error locally (do not share raw account data)')
    try:
        obj = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f'{kind}: non-JSON response') from exc
    if isinstance(obj, dict):
        if 'return_code' in obj and str(obj['return_code']) not in ('0', '00'):
            raise ValueError(f'{kind}: nonzero API return_code')
        if obj.get('success') is False:
            raise ValueError(f'{kind}: API success=false')
    return obj, 'json_received'


def money(x, label):
    try:
        d = Decimal(str(x).strip().replace(',', ''))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f'{label}: invalid number') from exc
    if not d.is_finite() or d < 0:
        raise ValueError(f'{label}: must be finite and nonnegative')
    return d


def prices_and_weights():
    series = {}
    for sym in SYMBOLS:
        path = Path('data') / f'{sym}.csv'
        df = pd.read_csv(path)
        if not {'Date', 'Close'}.issubset(df.columns):
            raise ValueError(f'{path}: Date/Close columns missing')
        dates = pd.to_datetime(df['Date'], utc=True, errors='coerce')
        close = pd.to_numeric(df['Close'], errors='coerce')
        s = pd.Series(close.values, index=dates).dropna().sort_index()
        s = s[~s.index.duplicated(keep='last')]
        if s.empty or (s <= 0).any():
            raise ValueError(f'{path}: invalid close prices')
        series[sym] = s
    prices = pd.concat(series, axis=1, join='inner').dropna().sort_index()
    if len(prices) < 61:
        raise ValueError('At least 61 common daily closes required')
    age = (pd.Timestamp.now(tz='UTC').normalize() - prices.index[-1].normalize()).days
    if age < 0 or age > 5:
        raise ValueError(f'Price data stale/future: last={prices.index[-1].date()}, age={age} days')
    vol = prices.pct_change().tail(60).std(ddof=1)
    if vol.isna().any() or (vol <= 0).any():
        raise ValueError('Invalid 60-day volatility')
    raw = (1 / vol).to_dict()
    remaining = set(SYMBOLS)
    weights = {}
    capacity = 1.0
    while remaining:
        total = sum(raw[s] for s in remaining)
        proposed = {s: capacity * raw[s] / total for s in remaining}
        excess = [s for s in remaining if proposed[s] > 0.45 + 1e-10]
        if not excess:
            weights.update(proposed)
            break
        for s in excess:
            weights[s] = 0.45
            capacity -= 0.45
            remaining.remove(s)
    return prices.iloc[-1].to_dict(), weights, str(prices.index[-1].date())


def main():
    parser = argparse.ArgumentParser(description='STEP23 v3 buy-only read-only $3000 sleeve preview')
    parser.add_argument('action', choices=['plan'])
    parser.add_argument('--profile', default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--budget-usd', default='3000', help='Maximum allocation, default 3000 USD')
    parser.add_argument('--fee-rate', default='0.001', help='Estimated buy fee rate')
    parser.add_argument('--timeout', type=int, default=35)
    args = parser.parse_args()
    if not args.confirm_real_read:
        parser.error('Live READ-ONLY queries require --confirm-real-read')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', args.profile):
        parser.error('Invalid profile')
    if not 5 <= args.timeout <= 120 or not shutil.which('kiwoomcli'):
        parser.error('Invalid timeout or kiwoomcli not installed')
    try:
        budget = money(args.budget_usd, 'budget')
        fee = money(args.fee_rate, 'fee')
        if budget <= 0 or budget > 1000000 or fee > Decimal('0.02'):
            raise ValueError('Budget/fee out of allowed range')
        balance, _ = cli('balance', args.profile, args.timeout)
        cash, _ = cli('cash', args.profile, args.timeout)
        orders, order_status = cli('open-orders', args.profile, args.timeout)
        if isinstance(orders, list) and len(orders) == 0:
            order_status = 'confirmed_no_open_orders'
        if order_status != 'confirmed_no_open_orders':
            raise ValueError('Cannot verify absence of open orders')
        if not isinstance(balance, dict) or not isinstance(balance.get('result_list'), list):
            raise ValueError('Invalid balance holdings response')
        holdings = balance['result_list']
        # Read/validate holdings shape but never trade or liquidate any of them.
        for item in holdings:
            if not isinstance(item, dict) or 'stk_cd' not in item or 'qty' not in item:
                raise ValueError('Invalid holdings row')
            money(item['qty'], 'holding quantity')
        if not isinstance(cash, dict) or not isinstance(cash.get('result_list'), list):
            raise ValueError('Invalid currency cash response')
        usd_rows = [r for r in cash['result_list'] if isinstance(r, dict) and
                    str(r.get('crnc_code', '')).strip().upper() == 'USD']
        if len(usd_rows) != 1:
            raise ValueError('Expected exactly one USD cash row')
        available_usd = money(usd_rows[0].get('fc_ord_alowa'), 'USD orderable cash')
        spend_cap = min(budget, available_usd)
        if spend_cap <= 0:
            raise ValueError('No USD orderable cash')
        prices, weights, price_date = prices_and_weights()
        # This is an INCREMENTAL BUY plan, not a rebalance of the existing account.
        # Each ticker receives its own budget share. Remainder is left unspent.
        rows = []
        estimated_total = Decimal('0')
        for sym in SYMBOLS:
            p = money(prices[sym], 'reference close')
            allocation = spend_cap * Decimal(str(weights[sym]))
            quantity = int(allocation // (p * (Decimal('1') + fee)))
            cost = p * quantity * (Decimal('1') + fee)
            estimated_total += cost
            rows.append({'Symbol': sym, 'Action': 'BUY_PREVIEW_ONLY',
                         'Reference_Close_USD': round(float(p), 4),
                         'Target_Weight': round(weights[sym], 6),
                         'Proposed_Buy_Shares': quantity,
                         'Proposed_Sell_Shares': 0,
                         'Estimated_Cost_With_Fee_USD': round(float(cost), 2)})
        if estimated_total > spend_cap:
            raise ValueError('Estimated purchases exceed allowed spend cap')
        OUT.mkdir(exist_ok=True)
        sensitive_path = OUT / 'local_order_preview_SENSITIVE.csv'
        pd.DataFrame(rows).to_csv(sensitive_path, index=False)
        summary = {'generated_utc': datetime.now(timezone.utc).isoformat(),
                   'profile_alias': args.profile, 'mode': 'buy_only_separate_budget',
                   'requested_budget_usd': str(budget),
                   'read_only': True, 'order_submission_enabled': False,
                   'existing_holdings_untouched': True, 'proposed_sell_shares_all_zero': True,
                   'open_orders_status': order_status, 'usd_cash_row_validated': True,
                   'budget_limited_by_available_usd': available_usd < budget,
                   'price_date': price_date, 'price_source': 'local_daily_csv_close',
                   'quote_is_not_live': True,
                   'warning': 'Indicative only; live prices, FX, buying power, broker fees, and risk checks required before real orders.'}
        (OUT / 'readiness_redacted.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print('STEP23 v3 BUY-ONLY preview created.')
        print('Existing holdings were not sold or used to fund purchases.')
        print('Preview:', sensitive_path)
        print('Safe status:', OUT / 'readiness_redacted.json')
        print('No orders sent.')
        return 0
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, subprocess.TimeoutExpired, pd.errors.EmptyDataError) as exc:
        print('BLOCKED:', str(exc), file=sys.stderr)
        print('No orders sent.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
