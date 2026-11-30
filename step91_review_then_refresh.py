#!/usr/bin/env python3
"""STEP 91: unlimited-time strategy review, then per-symbol read-only quote refresh.
NO ORDER SUBMISSION CODE. All live execution gates remain BLOCKED.
"""
import argparse
import json
import subprocess
from datetime import datetime, timedelta, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
SYMBOLS = [('TSLA', 1), ('NVDA', 3), ('QQQ', 1)]  # historical candidates, NOT final optimized orders
OUT = Path('step23_kiwoom_results/step91_review_refresh_report.json')

def now():
    return datetime.now(NY)

def quote(profile, symbol):
    cmd = ['kiwoomcli', 'overseas', 'orderbooks', 'list', '--exchange', 'NASDAQ',
           '--code', symbol, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=25, check=False)
        if p.returncode != 0:
            return {'state': 'BLOCKED', 'reason': 'CLI_NONZERO_EXIT'}
        data = json.loads(p.stdout)
        if not isinstance(data, dict) or str(data.get('return_code')) != '0':
            return {'state': 'BLOCKED', 'reason': 'API_NONZERO_OR_BAD_RESPONSE'}
        if str(data.get('stk_cd', '')).upper() != symbol:
            return {'state': 'BLOCKED', 'reason': 'SYMBOL_MISMATCH'}
        ask = Decimal(str(data['sel_1bid']))
        bid = Decimal(str(data['buy_1bid']))
        if not ask.is_finite() or not bid.is_finite() or ask <= 0 or bid <= 0 or bid > ask:
            return {'state': 'BLOCKED', 'reason': 'INVALID_BOOK'}
        dt = str(data['dt'])
        tm = str(data['bid_tm'])
        stamp = datetime.strptime(dt + ' ' + tm, '%Y%m%d %H:%M').replace(tzinfo=NY)
        # Minute precision: allow up to 59 seconds of forward rounding, but never call it verified.
        age = (now() - stamp).total_seconds()
        fresh = 0 <= age <= 60
        return {'state': 'REFERENCE_ONLY' if fresh else 'BLOCKED',
                'ask_usd': str(ask), 'bid_usd': str(bid),
                'quote_timestamp_ny': stamp.isoformat(), 'age_seconds': round(age, 1),
                'fresh': fresh, 'reason': None if fresh else 'STALE_OR_FUTURE_TIMESTAMP'}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, InvalidOperation):
        return {'state': 'BLOCKED', 'reason': 'QUOTE_PARSE_OR_TRANSPORT_ERROR'}

def main():
    parser = argparse.ArgumentParser(description='STEP 91 safe review and per-symbol read-only refresh')
    parser.add_argument('--profile', default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--review', action='store_true')
    args = parser.parse_args()
    print('STEP91: SEQUENTIAL REVIEW + READ-ONLY REFRESH — LIVE EXECUTION BLOCKED')
    print('Historical candidate quantities only; not a final strategy order.')
    reviews = {}
    if args.review:
        print('Review has NO expiry; any future live order must use a newly generated ticket.')
        for idx, (sym, qty) in enumerate(SYMBOLS, 1):
            expected = f'REVIEW {sym} {idx}'
            print(f'[{idx}/3] {sym} BUY {qty} — REVIEW ONLY; no live price authorized')
            try:
                typed = input(f"Type '{expected}' to acknowledge, or Enter to stop: ").strip()
            except (EOFError, KeyboardInterrupt):
                typed = ''
            reviews[sym] = typed == expected
            if not reviews[sym]:
                print('Review stopped. No orders sent.')
                break
    else:
        print('No review performed (add --review).')
    all_reviewed = all(reviews.get(sym, False) for sym, _ in SYMBOLS)
    quotes = {}
    if all_reviewed and args.confirm_real_read:
        print('All reviews acknowledged. Refreshing reference quotes independently per symbol.')
        for sym, _ in SYMBOLS:
            quotes[sym] = quote(args.profile, sym)
            print(f'{sym}: {json.dumps(quotes[sym], ensure_ascii=False)}')
    elif all_reviewed:
        print('Quote refresh skipped: --confirm-real-read required.')
    checked = now()
    weekday_regular = checked.weekday() < 5 and time(9, 30) <= checked.time() < time(16, 0)
    gates = {
        'all_three_reviewed': 'PASS_REHEARSAL_ONLY' if all_reviewed else 'BLOCKED',
        'weekday_regular_session_window': 'PASS_TIME_ONLY' if weekday_regular else 'BLOCKED',
        'market_calendar_verified': 'BLOCKED',
        'actual_fee_independently_verified': 'BLOCKED',
        'historical_reconciliation_verified': 'BLOCKED',
        'broker_order_schema_verified': 'BLOCKED',
        'broker_linked_idempotency_verified': 'BLOCKED',
        'final_strategy_optimization_verified': 'BLOCKED',
        'explicit_live_order_approval': 'BLOCKED',
        'order_execution_enabled': 'BLOCKED',
    }
    report = {'step': 'STEP91', 'checked_ny': checked.isoformat(),
              'historical_candidates': dict(SYMBOLS), 'review_acknowledged': reviews,
              'quotes_reference_only': quotes, 'gates': gates,
              'broker_buy_sell_commands': 0, 'orders_sent': 0,
              'note': 'Review acknowledgement is not an order approval. No buy/sell code exists.'}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('GATES:', json.dumps(gates, ensure_ascii=False))
    print('Report:', OUT)
    print('NO LIVE ORDER APPROVAL. NO BUY/SELL COMMANDS. NO ORDERS SENT.')

if __name__ == '__main__':
    main()
