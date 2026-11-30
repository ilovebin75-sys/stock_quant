#!/usr/bin/env python3
"""STEP26: READ-ONLY Kiwoom US orderbook review. NEVER submits orders.

Uses sel_1bid as candidate ask and buy_1bid as candidate bid. Timestamp
fields dt/bid_tm are captured as *presence only*: their format, timezone,
and real-time freshness are NOT verified. This script NEVER approves trading.
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path

BASE = Path('step23_kiwoom_results')
PREVIEW = BASE / 'local_order_preview_SENSITIVE.csv'
REPORT = BASE / 'step26_status_redacted.json'
CAP = Decimal('3000')
EXCHANGE = {'TSLA': 'NASDAQ', 'NVDA': 'NASDAQ', 'QQQ': 'NASDAQ'}


def number(value, label, allow_zero=False):
    try:
        d = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{label}: invalid numeric response') from exc
    if not d.is_finite() or d < 0 or (not allow_zero and d == 0):
        raise ValueError(f'{label}: invalid nonnegative value')
    return d


def quote_price(value, label):
    """Kiwoom price fields may carry a signed directional prefix.

    Only normalize the explicitly identified bid/ask price fields. This
    normalization is provisional; it never authorizes live execution.
    """
    try:
        raw = str(value).strip().replace(',', '')
        price = Decimal(raw)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{label}: invalid quote price') from exc
    if not price.is_finite() or price == 0:
        raise ValueError(f'{label}: missing or zero quote price')
    return abs(price)


def validate_quote_date(data, symbol):
    raw = str(data.get('dt', '')).strip()
    try:
        quote_day = datetime.strptime(raw, '%Y%m%d').date()
    except ValueError as exc:
        raise ValueError(f'{symbol}: quote date missing/invalid') from exc
    today_utc = datetime.now(timezone.utc).date()
    if quote_day > today_utc or (today_utc - quote_day).days > 1:
        raise ValueError(f'{symbol}: stale quote date ({raw}); wait for market session')
    # Date alone cannot prove a fresh or executable quote.
    return quote_day


def cli(cmd, timeout):
    p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)
    if p.returncode != 0:
        raise ValueError(f'CLI query failed (exit={p.returncode}); inspect locally; no raw data logged')
    try:
        obj = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError('CLI response was not valid JSON') from exc
    if not isinstance(obj, dict) or str(obj.get('return_code', '0')) not in ('0', '00'):
        raise ValueError('CLI API unsuccessful or response shape unexpected')
    return obj


def save_report(report):
    BASE.mkdir(exist_ok=True)
    temp = REPORT.with_suffix('.json.tmp')
    with temp.open('w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    os.chmod(temp, 0o600)
    os.replace(temp, REPORT)


def main():
    parser = argparse.ArgumentParser(description='STEP26 read-only orderbook review; NEVER places orders')
    parser.add_argument('action', choices=['check'])
    parser.add_argument('--profile', default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--fee-rate', default='0.001', help='Assumed fee rate (not verified with broker)')
    args = parser.parse_args()
    if not args.confirm_real_read:
        parser.error('Specify --confirm-real-read for real-account READ-ONLY queries')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', args.profile):
        parser.error('Invalid profile alias')
    if not 5 <= args.timeout <= 120:
        parser.error('Timeout must be 5..120 seconds')
    if not shutil.which('kiwoomcli'):
        parser.error('kiwoomcli not found; export PATH="$HOME/.local/bin:$PATH"')
    fee = number(args.fee_rate, 'fee rate', allow_zero=True)
    if fee > Decimal('0.02'):
        parser.error('Fee rate above 2% is not supported')

    result = {
        'checked_utc': datetime.now(timezone.utc).isoformat(),
        'profile_alias': args.profile, 'status': 'BLOCKED',
        'broker_orders_sent': False, 'order_submission_enabled': False,
        'budget_cap_usd': str(CAP), 'existing_holdings_sell_allowed': False,
        'orderbook_fields_read': False, 'timestamp_freshness_verified': False,
        'live_execution_approved': False, 'blocking_reasons': [],
        'review_warnings': ['Quote timestamp format/timezone and market session not independently verified.',
                            'Broker fee schedule, cumulative fills, and persistent budget accounting not reconciled.',
                            'Signed quote normalization is provisional; market-session and intraday quote freshness are NOT verified.']
    }
    try:
        if (BASE / 'STOP_AUTOTRADING').exists():
            raise ValueError('Emergency STOP file exists')
        if not PREVIEW.exists():
            raise ValueError('STEP23 preview missing')
        step25 = Path(__file__).with_name('step25_kiwoom_preflight.py')
        if not step25.exists():
            raise ValueError('STEP25 script missing beside STEP26')
        check = subprocess.run([sys.executable, str(step25), 'check', '--profile', args.profile,
                                '--confirm-real-read', '--timeout', str(args.timeout)],
                               text=True, capture_output=True, timeout=args.timeout * 4, check=False)
        if check.returncode:
            raise ValueError('STEP25 preflight blocked; run STEP25 check locally')
        status_path = BASE / 'step25_status_redacted.json'
        with status_path.open(encoding='utf-8') as f:
            prior = json.load(f)
        if prior.get('status') != 'REVIEW_ONLY' or prior.get('broker_cash_rechecked') is not True or prior.get('broker_open_orders_rechecked') is not True:
            raise ValueError('STEP25 fresh broker checks not confirmed')
        with PREVIEW.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        if len(rows) != 3 or {r.get('Symbol') for r in rows} != set(EXCHANGE):
            raise ValueError('STEP23 symbols/rows invalid')
        allocation = {}
        proposed = {}
        for row in rows:
            sym = row['Symbol']
            if row.get('Action') != 'BUY_PREVIEW_ONLY' or number(row.get('Proposed_Sell_Shares'), 'sell shares', True) != 0:
                raise ValueError('Only buy-only previews allowed')
            qty = number(row.get('Proposed_Buy_Shares'), 'proposed shares', True)
            if qty != qty.to_integral_value() or qty > 100:
                raise ValueError('Invalid proposed quantity')
            weight = number(row.get('Target_Weight'), 'target weight', True)
            if weight > 1:
                raise ValueError('Target weight exceeds 100%')
            allocation[sym] = CAP * weight
            proposed[sym] = int(qty)
        if sum(allocation.values()) > CAP * Decimal('1.00001'):
            raise ValueError('Target weights exceed budget')
        if sum(proposed.values()) == 0:
            raise ValueError('STEP23 preview has no buy shares')
        # Fresh orderbook API calls. Do not treat presence of dt/bid_tm as proof of freshness.
        preview = []
        total = Decimal('0')
        for sym, exchange in EXCHANGE.items():
            data = cli(['kiwoomcli', 'overseas', 'orderbooks', 'list', '--exchange', exchange,
                        '--code', sym, '--profile', args.profile, '--format', 'json'], args.timeout)
            returned_code = str(data.get('stk_cd', '')).strip().upper()
            if returned_code != sym:
                raise ValueError(f'{sym}: broker returned unexpected ticker')
            validate_quote_date(data, sym)
            ask = quote_price(data.get('sel_1bid'), f'{sym} ask')
            bid = quote_price(data.get('buy_1bid'), f'{sym} bid')
            if ask < bid:
                raise ValueError(f'{sym}: crossed bid/ask; refuse to use quote')
            if ask > bid * Decimal('1.05'):
                raise ValueError(f'{sym}: spread above 5%; quote may be illiquid/stale')
            # Calculate fresh indicative quantities independently of historical quantities.
            qty = int((allocation[sym] / (ask * (1 + fee))).to_integral_value(rounding=ROUND_FLOOR))
            qty = min(qty, 100)
            cost = ask * qty * (1 + fee)
            total += cost
            preview.append({'symbol': sym, 'indicative_buy_shares': qty,
                            'ask_present': True, 'bid_present': True,
                            'dt_present': bool(str(data.get('dt', '')).strip()),
                            'bid_tm_present': bool(str(data.get('bid_tm', '')).strip())})
        if total > CAP:
            raise ValueError('Live-ask indicative cost exceeds $3000 cap')
        if sum(x['indicative_buy_shares'] for x in preview) == 0:
            raise ValueError('No affordable shares using orderbook ask prices')
        # Never write sensitive prices, quantities or account amounts to the status file.
        result['orderbook_fields_read'] = True
        result['status'] = 'REVIEW_ONLY'
        result['symbols_checked'] = [x['symbol'] for x in preview]
        result['symbols_with_indicative_buy'] = sum(x['indicative_buy_shares'] > 0 for x in preview)
        result['timestamp_fields_present_for_all'] = all(x['dt_present'] and x['bid_tm_present'] for x in preview)
        print('STEP26: REVIEW_ONLY')
        print('TSLA/NVDA/QQQ orderbook ask/bid read; $3000 cap checked for indicative buy-only plan.')
        print('Quote freshness/session and cumulative fills NOT verified. Execution NOT approved.')
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        result['blocking_reasons'].append(str(exc))
        print('STEP26: BLOCKED')
        print('BLOCKED:', exc)
    finally:
        save_report(result)
        print('Status:', REPORT)
        print('No broker orders sent.')
    return 0 if result['status'] == 'REVIEW_ONLY' else 2


if __name__ == '__main__':
    sys.exit(main())
