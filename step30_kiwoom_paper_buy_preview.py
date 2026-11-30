#!/usr/bin/env python3
"""STEP30: read-only Kiwoom quote-based paper buy preview. NEVER submits orders."""
import argparse
import json
import os
import subprocess
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path('step23_kiwoom_results')
LEDGER = ROOT / 'strategy_001_ledger.json'
STEP29 = ROOT / 'step29_status_redacted.json'
OUT = ROOT / 'step30_paper_preview_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = Decimal('3000.00')


def number(value, signed_quote=False):
    try:
        d = Decimal(str(value).strip().replace(',', ''))
        if signed_quote:
            d = abs(d)  # Kiwoom overseas quotes may encode down moves as negative price strings.
        if not d.is_finite() or d < 0:
            raise ValueError('invalid number')
        return d
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('invalid numeric field')


def save(status, reason, rows=None):
    ROOT.mkdir(exist_ok=True)
    payload = {'step': 30, 'status': status, 'reason': reason,
               'checked_utc': datetime.now(timezone.utc).isoformat(),
               'symbols': list(SYMBOLS), 'budget_usd': str(BUDGET),
               'real_orders_enabled': False, 'execution_approved': False,
               'fills_reconciled': False, 'quote_freshness_verified': False,
               'paper_preview': rows or []}
    tmp = OUT.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, OUT)
    print(f'STEP30: {status}')
    print(reason)
    if rows:
        for row in rows:
            print(f"{row['ticker']}: indicative ask ${row['ask_usd']}, paper shares {row['paper_shares']}, estimated ${row['estimated_usd']}")
        print(f"Estimated total: ${sum((Decimal(r['estimated_usd']) for r in rows), Decimal(0)):.2f}")
    print(f'Status: {OUT}')
    print('Execution NOT approved; no broker orders sent.')


def check(args):
    if args.profile != 'quant_bin' or not args.confirm_real_read:
        return save('BLOCKED', 'Expected profile quant_bin and explicit --confirm-real-read.')
    try:
        d = json.loads(LEDGER.read_text(encoding='utf-8'))
        if (d.get('schema_version') != 1 or d.get('strategy_id') != 'kiwoom_us_quant_001'
            or d.get('profile_alias') != args.profile or d.get('symbols') != list(SYMBOLS)
            or number(d.get('budget_usd')) != BUDGET or d.get('real_order_enabled') is not False
            or d.get('broker_reconciliation') != 'NOT_VERIFIED'):
            raise ValueError('ledger configuration')
        fills = d.get('confirmed_fills')
        pending = d.get('pending_orders')
        if not isinstance(fills, list) or not isinstance(pending, list) or fills or pending:
            raise ValueError('nonzero or unknown ledger history; paper preview only supports zero-start')
        p = json.loads(STEP29.read_text(encoding='utf-8'))
        stamp = datetime.fromisoformat(p['checked_utc'])
        if (p.get('status') != 'REVIEW_ONLY' or p.get('target_holdings_presence') != {s:'ZERO_SHARES' for s in SYMBOLS}
            or p.get('profile_alias') != args.profile or p.get('execution_approved') is not False
            or stamp.tzinfo is None or not timedelta(0) <= datetime.now(timezone.utc)-stamp <= timedelta(hours=24)):
            raise ValueError('STEP29 is not fresh or does not confirm zero target holdings')
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return save('BLOCKED', 'Local ledger or STEP29 zero-holdings check missing/stale/invalid; rerun STEP29.')

    now_ny = datetime.now(ZoneInfo('America/New_York'))
    if now_ny.weekday() >= 5 or not (9 * 60 + 35 <= now_ny.hour * 60 + now_ny.minute < 16 * 60):
        return save('BLOCKED', 'Outside conservative US weekday regular-hours window (09:35-16:00 New York). Holidays NOT checked.')

    asks = {}
    for ticker in SYMBOLS:
        cmd = ['kiwoomcli', 'overseas', 'orderbooks', 'list', '--exchange', 'NASDAQ',
               '--code', ticker, '--profile', args.profile, '--format', 'json']
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout)
            if result.returncode != 0:
                raise ValueError('CLI failure')
            data = json.loads(result.stdout)
            if data.get('return_code') != 0:
                raise ValueError('API failure')
            if data.get('stk_cd', ticker).strip().upper() != ticker:
                raise ValueError('ticker mismatch')
            # Date-only check is NOT intraday quote freshness verification.
            if str(data.get('dt', '')).strip() != now_ny.strftime('%Y%m%d'):
                raise ValueError('quote date differs from New York calendar date')
            ask = number(data.get('sel_1bid'), signed_quote=True)
            bid = number(data.get('buy_1bid'), signed_quote=True)
            if ask <= 0 or bid <= 0 or ask < bid:
                raise ValueError('invalid/crossed best bid/ask')
            asks[ticker] = ask
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, AttributeError, json.JSONDecodeError):
            return save('BLOCKED', f'{ticker} quote unavailable, stale, or invalid; no partial preview published.')

    # Equal-dollar weights are an illustrative STEP30 assumption, not the optimized STEP23 weights.
    allocation = BUDGET / Decimal(len(SYMBOLS))
    rows = []
    for ticker in SYMBOLS:
        ask = asks[ticker]
        qty = int((allocation / ask).to_integral_value(rounding=ROUND_FLOOR))
        estimate = ask * qty
        rows.append({'ticker': ticker, 'ask_usd': str(ask), 'paper_shares': qty,
                     'estimated_usd': str(estimate), 'allocation_rule': 'equal_dollar_illustration'})
    total = sum((Decimal(x['estimated_usd']) for x in rows), Decimal(0))
    if total > BUDGET:
        return save('BLOCKED', 'Estimated paper total exceeds $3000.')
    return save('REVIEW_ONLY', 'Illustrative equal-dollar paper preview only. Fees, holidays, intraday quote freshness, cash, open orders and cumulative fills NOT verified.', rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    p = sub.add_parser('check')
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--timeout', type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 120:
        parser.error('--timeout must be 1..120')
    check(args)
