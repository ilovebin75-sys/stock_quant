#!/usr/bin/env python3
"""STEP31: 60-day inverse-volatility, max 45% weight, fee-aware PAPER preview.
READ ONLY: overseas orderbook quote lookup only. NEVER places broker orders.
Requires local data/{TSLA,NVDA,QQQ}.csv with Date,Close and STEP28/29 files.
"""
import argparse
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path('step23_kiwoom_results')
LEDGER = ROOT / 'strategy_001_ledger.json'
STEP29 = ROOT / 'step29_status_redacted.json'
OUTPUT = ROOT / 'step31_paper_preview_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = Decimal('3000.00')
CAP = Decimal('0.45')


def positive(x):
    try:
        d = Decimal(str(x).strip().replace(',', ''))
        if not d.is_finite() or d <= 0:
            raise ValueError()
        return d
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('invalid positive number')


def write(status, reason, rows=None, info=None):
    ROOT.mkdir(exist_ok=True)
    obj = {'step': 31, 'status': status, 'reason': reason,
           'checked_utc': datetime.now(timezone.utc).isoformat(),
           'profile_alias': 'quant_bin', 'symbols': list(SYMBOLS),
           'budget_usd': str(BUDGET), 'real_orders_enabled': False,
           'execution_approved': False, 'broker_fills_reconciled': False,
           'broker_cash_verified': False, 'broker_open_orders_verified': False,
           'intraday_quote_freshness_verified': False,
           'rows': rows or [], 'details': info or {}}
    tmp = OUTPUT.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUTPUT)
    print('STEP31:', status)
    print(reason)
    for r in rows or []:
        print(f"{r['ticker']}: weight {r['target_weight_pct']}%, ask ${r['ask_usd']}, "
              f"paper shares {r['paper_shares']}, gross ${r['gross_usd']}, fee reserve ${r['fee_reserve_usd']}")
    if info and 'estimated_total_with_fee_usd' in info:
        print('Estimated gross: $' + info['estimated_gross_usd'])
        print('Estimated total including fee reserve: $' + info['estimated_total_with_fee_usd'])
        print('Unallocated budget (estimate): $' + info['unallocated_usd'])
    print('Status:', OUTPUT)
    print('Execution NOT approved; no broker orders sent.')


def weights_from_history():
    series = {}
    last_dates = {}
    for ticker in SYMBOLS:
        path = Path('data') / f'{ticker}.csv'
        df = pd.read_csv(path)
        if not {'Date', 'Close'}.issubset(df.columns):
            raise ValueError(f'{path}: Date/Close missing')
        dt = pd.to_datetime(df['Date'], utc=True, errors='coerce')
        cl = pd.to_numeric(df['Close'], errors='coerce')
        s = pd.Series(cl.values, index=dt).dropna().sort_index()
        s = s[~s.index.duplicated(keep='last')]
        if len(s) < 61 or (s <= 0).any():
            raise ValueError(f'{ticker}: fewer than 61 valid daily closes')
        last_dates[ticker] = s.index[-1]
        series[ticker] = s
    aligned = pd.concat(series, axis=1, join='inner').dropna().sort_index()
    if len(aligned) < 61:
        raise ValueError('fewer than 61 common closes')
    ny_today = datetime.now(ZoneInfo('America/New_York')).date()
    last = aligned.index[-1].date()
    age = (ny_today - last).days
    if age < 0 or age > 5:
        raise ValueError(f'historical close data stale/future dated: {last}')
    returns = aligned.pct_change().tail(60)
    vol = returns.std(ddof=1)
    if vol.isna().any() or (vol <= 0).any():
        raise ValueError('invalid 60-day volatility')
    inv = {s: Decimal(str(1 / vol[s])) for s in SYMBOLS}
    remain = set(SYMBOLS)
    w = {}
    remaining_weight = Decimal(1)
    while remain:
        denom = sum(inv[s] for s in remain)
        proposed = {s: remaining_weight * inv[s] / denom for s in remain}
        over = [s for s in remain if proposed[s] > CAP]
        if not over:
            w.update(proposed)
            break
        for s in over:
            w[s] = CAP
            remaining_weight -= CAP
            remain.remove(s)
    return w, last.isoformat()


def check(args):
    if args.profile != 'quant_bin' or not args.confirm_real_read:
        return write('BLOCKED', 'Expected quant_bin and --confirm-real-read.')
    try:
        ledger = json.loads(LEDGER.read_text(encoding='utf-8'))
        if (ledger.get('schema_version') != 1 or ledger.get('strategy_id') != 'kiwoom_us_quant_001'
            or ledger.get('profile_alias') != args.profile or ledger.get('symbols') != list(SYMBOLS)
            or positive(ledger.get('budget_usd')) != BUDGET
            or ledger.get('real_order_enabled') is not False
            or ledger.get('broker_reconciliation') != 'NOT_VERIFIED'
            or ledger.get('confirmed_fills') != [] or ledger.get('pending_orders') != []):
            raise ValueError('ledger state incompatible with zero-start preview')
        p = json.loads(STEP29.read_text(encoding='utf-8'))
        stamp = datetime.fromisoformat(p['checked_utc'])
        delta = datetime.now(timezone.utc) - stamp
        if (p.get('status') != 'REVIEW_ONLY' or p.get('profile_alias') != args.profile
            or p.get('target_holdings_presence') != {s:'ZERO_SHARES' for s in SYMBOLS}
            or p.get('execution_approved') is not False
            or stamp.tzinfo is None or not timedelta(0) <= delta <= timedelta(hours=24)):
            raise ValueError('STEP29 invalid or expired')
        weights, close_date = weights_from_history()
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
        return write('BLOCKED', 'Local ledger, STEP29 or historical data invalid/stale; refresh STEP29/data. ' + str(e)[:120])

    ny = datetime.now(ZoneInfo('America/New_York'))
    if ny.weekday() >= 5 or not (575 <= ny.hour * 60 + ny.minute < 960):
        return write('BLOCKED', 'Outside conservative NY weekday 09:35-16:00 window; holidays NOT verified.')
    asks = {}
    for ticker in SYMBOLS:
        cmd = ['kiwoomcli','overseas','orderbooks','list','--exchange','NASDAQ',
               '--code',ticker,'--profile',args.profile,'--format','json']
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout)
            if r.returncode != 0:
                raise ValueError('CLI/API failed')
            obj = json.loads(r.stdout)
            if obj.get('return_code') != 0 or str(obj.get('stk_cd', ticker)).upper() != ticker:
                raise ValueError('API code/ticker mismatch')
            if str(obj.get('dt', '')).strip() != ny.strftime('%Y%m%d'):
                raise ValueError('quote date not current New York day')
            ask = abs(positive(abs(Decimal(str(obj['sel_1bid']).strip().replace(',', '')))))
            bid = abs(positive(abs(Decimal(str(obj['buy_1bid']).strip().replace(',', '')))))
            if ask < bid:
                raise ValueError('crossed bid/ask')
            asks[ticker] = ask
        except (OSError, ValueError, TypeError, InvalidOperation, subprocess.TimeoutExpired, json.JSONDecodeError):
            return write('BLOCKED', f'{ticker}: quote failed, stale or invalid; no partial preview.')

    fee_rate = Decimal(str(args.fee_rate))
    rows = []
    gross_sum = Decimal(0)
    fee_sum = Decimal(0)
    for ticker in SYMBOLS:
        allocation = BUDGET * weights[ticker]
        ask = asks[ticker]
        shares = int((allocation / (ask * (Decimal(1) + fee_rate))).to_integral_value(rounding=ROUND_FLOOR))
        gross = ask * shares
        fee = (gross * fee_rate).quantize(Decimal('0.01'), rounding='ROUND_UP')
        # Account for rounding of estimated fee before committing quantity.
        while shares and gross + fee > allocation:
            shares -= 1
            gross = ask * shares
            fee = (gross * fee_rate).quantize(Decimal('0.01'), rounding='ROUND_UP')
        gross_sum += gross
        fee_sum += fee
        rows.append({'ticker': ticker, 'target_weight_pct': str((weights[ticker]*100).quantize(Decimal('0.01'))),
                     'ask_usd': str(ask), 'paper_shares': shares,
                     'gross_usd': str(gross.quantize(Decimal('0.01'))),
                     'fee_reserve_usd': str(fee), 'allocation_usd': str(allocation.quantize(Decimal('0.01'))),
                     'rule': 'inverse_vol_60d_capped_45pct'})
    total = gross_sum + fee_sum
    if total > BUDGET:
        return write('BLOCKED', 'Total including estimated fees exceeds $3000.')
    info = {'historical_close_date': close_date, 'fee_rate_assumption': str(fee_rate),
            'estimated_gross_usd': str(gross_sum.quantize(Decimal('0.01'))),
            'estimated_total_with_fee_usd': str(total.quantize(Decimal('0.01'))),
            'unallocated_usd': str((BUDGET-total).quantize(Decimal('0.01')))}
    return write('REVIEW_ONLY', 'Volatility-weighted PAPER preview; fee rate is an assumption. Broker cash, open orders, fills, market holidays and intraday quote freshness NOT verified.', rows, info)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['check'])
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--confirm-real-read', action='store_true')
    ap.add_argument('--timeout', type=int, default=30)
    ap.add_argument('--fee-rate', type=str, default='0.001', help='Illustrative fee reserve fraction (default 0.001 = 0.1%%)')
    args = ap.parse_args()
    try:
        fee = Decimal(args.fee_rate)
        if not fee.is_finite() or not Decimal(0) <= fee <= Decimal('0.05'):
            raise ValueError()
    except (ValueError, InvalidOperation):
        ap.error('--fee-rate must be a number between 0 and 0.05')
    if not 1 <= args.timeout <= 120:
        ap.error('--timeout must be 1..120')
    check(args)
