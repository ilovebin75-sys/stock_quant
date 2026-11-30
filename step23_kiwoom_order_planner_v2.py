#!/usr/bin/env python3
"""STEP23 Kiwoom READ-ONLY account inspection and fail-closed order planning.

No broker order endpoints are used. No raw responses or credentials are saved.
First run inspect to discover response paths (only field names/types are printed).
Then pass verified paths to plan; missing/ambiguous data blocks planning.
"""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

OUT = Path('step23_kiwoom_results')
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
NO_ORDERS_CODE = '571758'


def cli(kind, profile, timeout):
    cmd = ['kiwoomcli', 'overseas', 'accounts', kind, '--profile', profile, '--format', 'json']
    p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)
    if p.returncode:
        # Only exact, documented 'no outstanding orders' code is accepted.
        if kind == 'open-orders' and NO_ORDERS_CODE in (p.stderr + p.stdout):
            return [], 'confirmed_no_open_orders'
        raise RuntimeError(f'{kind}: API/CLI failed (exit={p.returncode}). Inspect CLI error locally; no sensitive output recorded.')
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'{kind}: response is not valid JSON') from exc
    if isinstance(data, dict):
        for k in ('return_code', 'rt_cd'):
            if k in data and str(data[k]) not in ('0', '00'):
                raise RuntimeError(f'{kind}: API returned non-success {k}; inspect locally')
        if data.get('success') is False:
            raise RuntimeError(f'{kind}: API reports failure')
    return data, 'json_received'


def structure(value, path='$', depth=0, max_depth=5):
    if depth > max_depth:
        return []
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if not isinstance(k, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', k):
                continue
            # Show field paths only, never field values.
            child = f'{path}.{k}'
            out.append((child, type(v).__name__))
            out.extend(structure(v, child, depth + 1, max_depth))
        return out[:150]
    if isinstance(value, list):
        return structure(value[0], path + '[0]', depth + 1, max_depth) if value else [(path + '[0]', 'empty_list')]
    return []


def get_path(data, path):
    if not path or not path.startswith('$'):
        raise ValueError('Field path must start with $')
    obj = data
    tokens = re.findall(r'\.([A-Za-z][A-Za-z0-9_]*)|\[(\d+)\]', path[1:])
    if not tokens or ''.join('.'+a if a else '['+b+']' for a,b in tokens) != path[1:]:
        raise ValueError(f'Invalid path syntax: {path}')
    for key, index in tokens:
        obj = obj[key] if key else obj[int(index)]
    return obj


def number(x, label):
    if isinstance(x, bool) or x is None:
        raise ValueError(f'{label}: missing numeric value')
    if isinstance(x, str):
        x = x.strip().replace(',', '')
    try:
        v = float(x)
    except (ValueError, TypeError) as exc:
        raise ValueError(f'{label}: invalid numeric value') from exc
    if not math.isfinite(v) or v < 0:
        raise ValueError(f'{label}: must be finite and nonnegative')
    return v


def read_prices():
    data = {}
    for ticker in SYMBOLS:
        path = Path('data') / (ticker + '.csv')
        df = pd.read_csv(path)
        if 'Date' not in df or 'Close' not in df:
            raise ValueError(f'{path}: requires Date and Close columns')
        df['Date'] = pd.to_datetime(df['Date'], utc=True, errors='coerce')
        df['Close'] = pd.to_numeric(df['Close'], errors='coerce')
        df = df.dropna(subset=['Date', 'Close']).sort_values('Date')
        if df.empty or (df.Close <= 0).any():
            raise ValueError(f'{path}: invalid prices')
        data[ticker] = df.set_index('Date')['Close']
    closes = pd.concat(data, axis=1, join='inner').dropna().sort_index()
    if len(closes) < 61:
        raise ValueError('At least 61 common trading dates required')
    latest = closes.index[-1]
    # Strict safety check: stale data cannot be used to generate actionable orders.
    age = (pd.Timestamp.now(tz='UTC').normalize() - latest.normalize()).days
    if age < 0 or age > 5:
        raise ValueError(f'Price data is stale/future dated: last={latest.date()}, age={age} days. Refresh data.')
    return closes


def capped_weights(closes):
    returns = closes.pct_change()
    vol = returns.tail(60).std(ddof=1)
    if vol.isna().any() or (vol <= 0).any():
        raise ValueError('Volatility invalid')
    inv = 1.0 / vol
    raw = (inv / inv.sum()).to_dict()
    capped = {}
    remaining = set(SYMBOLS)
    capacity = 1.0
    while remaining:
        total = sum(raw[s] for s in remaining)
        trial = {s: capacity * raw[s] / total for s in remaining}
        excess = [s for s in remaining if trial[s] > 0.45 + 1e-10]
        if not excess:
            capped.update(trial)
            break
        for s in excess:
            capped[s] = 0.45
            capacity -= 0.45
            remaining.remove(s)
    return capped


def main():
    ap = argparse.ArgumentParser(description='Kiwoom read-only STEP23; no orders sent')
    ap.add_argument('action', choices=['inspect', 'plan'])
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--confirm-real-read', action='store_true')
    ap.add_argument('--timeout', type=int, default=35)
    ap.add_argument('--positions-path', help='JSON path to holdings list, e.g. $.items')
    ap.add_argument('--symbol-key', help='Holdings symbol field name')
    ap.add_argument('--quantity-key', help='Holdings quantity field name')
    ap.add_argument('--usd-cash-path', help='JSON path to USD orderable cash (NOT total cash)')
    ap.add_argument('--fee', type=float, default=0.001)
    ap.add_argument('--usd-currency-code', default='USD', help='Exact currency code expected in cash rows')
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('Read-only live account calls require --confirm-real-read')
    if not re.fullmatch('[A-Za-z0-9_-]{1,40}', args.profile):
        ap.error('Invalid profile')
    if not 5 <= args.timeout <= 120 or not 0 <= args.fee <= 0.02:
        ap.error('Invalid timeout/fee')
    if not shutil.which('kiwoomcli'):
        ap.error('kiwoomcli not found')
    OUT.mkdir(exist_ok=True)
    try:
        balance, _ = cli('balance', args.profile, args.timeout)
        cash, _ = cli('cash', args.profile, args.timeout)
        orders, order_status = cli('open-orders', args.profile, args.timeout)
        if args.action == 'inspect':
            for name, obj in (('balance', balance), ('cash', cash), ('open-orders', orders)):
                print(f'\n{name} FIELD PATHS (names/types only; no values):')
                for path, typ in structure(obj):
                    print(f'  {path}: {typ}')
            print('\nOpen-orders status:', order_status)
            print('Field paths can contain sensitive identifiers. Review before sharing.')
            print('No orders sent; no raw account data saved.')
            return 0
        # Explicit paths from observed Kiwoom ust21070 / ust21110 response schema.
        # Never select result_list[0] as cash: the first row need not be USD.
        if any((args.positions_path, args.symbol_key, args.quantity_key, args.usd_cash_path)):
            raise ValueError('Custom field paths disabled for this verified-schema version')
        if order_status != 'confirmed_no_open_orders':
            # A successful JSON response is NOT necessarily proof of zero orders.
            raise ValueError('Open orders are not independently verified empty; planning blocked')
        if not isinstance(balance, dict) or not isinstance(cash, dict):
            raise ValueError('Unexpected response shape')
        positions = balance.get('result_list')
        if not isinstance(positions, list):
            raise ValueError('Positions path must point to a list')
        holdings = {s: 0.0 for s in SYMBOLS}
        outside = []
        for item in positions:
            if not isinstance(item, dict):
                raise ValueError('Malformed holding')
            symbol = str(item['stk_cd']).strip().upper()
            qty = number(item['qty'], 'quantity')
            available_to_sell = number(item['poss_qty'], 'sellable quantity')
            if available_to_sell > qty + 1e-6:
                raise ValueError('Sellable quantity exceeds holdings')
            if symbol in holdings and abs(qty-round(qty))>1e-8:
                raise ValueError('Fractional holdings: whole-share planner blocked')
            if symbol in holdings:
                holdings[symbol] += qty
            elif qty > 0:
                outside.append(symbol)
        if outside:
            raise ValueError('Account has other holdings; portfolio value incomplete. Planning blocked')
        currency_rows = cash.get('result_list')
        if not isinstance(currency_rows, list):
            raise ValueError('Missing currency cash rows')
        usd_rows = [r for r in currency_rows if isinstance(r,dict) and
                    str(r.get('crnc_code','')).strip().upper()==args.usd_currency_code.upper()]
        if len(usd_rows)!=1 or args.usd_currency_code.upper()!='USD':
            raise ValueError('Exactly one USD currency row is required')
        usd = number(usd_rows[0]['fc_ord_alowa'], 'USD orderable cash')
        # If other currency cash exists, it is deliberately excluded: no implicit FX.
        closes = read_prices()
        price = closes.iloc[-1].to_dict()
        weights = capped_weights(closes)
        equity = usd + sum(holdings[s] * price[s] for s in SYMBOLS)
        if equity <= 0:
            raise ValueError('Account equity must be positive')
        # Plan uses whole shares, no FX/margin, sells before buys. It is an
        # indicative plan ONLY; real execution requires broker live quotes,
        # buying-power confirmation and explicit authorization.
        target_shares = {s: math.floor(equity * weights[s] / price[s]) for s in SYMBOLS}
        sellable = {s: 0.0 for s in SYMBOLS}
        for item in positions:
            sym = str(item['stk_cd']).strip().upper()
            if sym in sellable:
                sellable[sym] += number(item['poss_qty'], 'sellable quantity')
        sells = {s: max(0, min(math.floor(sellable[s]), math.floor(holdings[s] - target_shares[s]))) for s in SYMBOLS}
        buys = {s: max(0, math.floor(target_shares[s] - holdings[s])) for s in SYMBOLS}
        available = usd + sum(sells[s] * price[s] * (1 - args.fee) for s in SYMBOLS)
        # Reduce purchases if estimated cash including fees is insufficient.
        for s in sorted(SYMBOLS, key=lambda x: buys[x] * price[x], reverse=True):
            affordable = math.floor(max(0, available) / (price[s] * (1 + args.fee)))
            buys[s] = min(buys[s], affordable)
            available -= buys[s] * price[s] * (1 + args.fee)
        if available < -1e-7:
            raise ArithmeticError('Negative estimated cash')
        rows = []
        for s in SYMBOLS:
            rows.append(dict(Symbol=s, Reference_Close=round(price[s], 4),
                             Current_Shares=holdings[s], Target_Weight=round(weights[s], 6),
                             Sell_Shares=sells[s], Buy_Shares=buys[s]))
        # Sensitive: local-only. Never upload this file without checking it.
        output = OUT / 'local_order_preview_SENSITIVE.csv'
        pd.DataFrame(rows).to_csv(output, index=False)
        summary = {'generated_utc': datetime.now(timezone.utc).isoformat(),
                   'read_only': True, 'orders_enabled': False,
                   'open_orders': order_status, 'holdings_validated': True,
                   'usd_cash_currency_row_verified': True,
                   'price_date': str(closes.index[-1].date()),
                   'estimated_cash_nonnegative': True,
                   'note': 'Research-only preview. Not a broker executable order.'}
        (OUT / 'readiness_redacted.json').write_text(json.dumps(summary, indent=2))
        print('Local preview saved:', output)
        print('Sensitive values omitted from terminal. No orders sent.')
        return 0
    except (ValueError, KeyError, IndexError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        # Avoid printing API response or arbitrary field contents.
        print('BLOCKED:', str(exc), file=sys.stderr)
        print('No orders sent.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
