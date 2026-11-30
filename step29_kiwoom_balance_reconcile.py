#!/usr/bin/env python3
"""STEP29: read-only Kiwoom holdings versus local zero-start ledger; never sends orders."""
import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
LEDGER = ROOT / 'strategy_001_ledger.json'
STATUS = ROOT / 'step29_status_redacted.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = Decimal('3000.00')


def dec(v):
    try:
        x = Decimal(str(v).replace(',', '').strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('unparseable numeric field')
    if not x.is_finite() or x < 0:
        raise ValueError('invalid nonnegative numeric field')
    return x


def write_status(status, reason, counts=None):
    ROOT.mkdir(parents=True, exist_ok=True)
    payload = {'step': 29, 'status': status, 'reason': reason,
               'checked_utc': datetime.now(timezone.utc).isoformat(),
               'profile_alias': 'quant_bin', 'symbols': list(SYMBOLS),
               'budget_usd': '3000.00', 'real_orders_enabled': False,
               'broker_fills_reconciled': False, 'execution_approved': False}
    if counts is not None:
        payload['target_holdings_presence'] = counts
    tmp = STATUS.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATUS)
    print(f'STEP29: {status}')
    print(reason)
    if counts is not None:
        for symbol in SYMBOLS:
            print(f'{symbol}: {counts[symbol]}')
    print('Broker fills/history NOT reconciled; execution NOT approved.')
    print(f'Status: {STATUS}')
    print('No broker orders sent.')


def run(args):
    if not args.confirm_real_read:
        write_status('BLOCKED', 'Explicit --confirm-real-read required for live account balance query.')
        return
    if args.profile != 'quant_bin':
        write_status('BLOCKED', 'Profile mismatch; expected quant_bin.')
        return
    try:
        d = json.loads(LEDGER.read_text(encoding='utf-8'))
        if (d.get('schema_version') != 1 or d.get('strategy_id') != 'kiwoom_us_quant_001'
                or d.get('profile_alias') != args.profile or d.get('symbols') != list(SYMBOLS)
                or dec(d.get('budget_usd')) != BUDGET or d.get('real_order_enabled') is not False):
            raise ValueError('ledger configuration mismatch')
        fills, pending = d.get('confirmed_fills'), d.get('pending_orders')
        if not isinstance(fills, list) or not isinstance(pending, list):
            raise ValueError('ledger transaction lists missing')
        filled = sum((dec(x['amount_usd']) for x in fills), Decimal(0))
        reserved = sum((dec(x['reserved_usd']) for x in pending), Decimal(0))
        if filled + reserved > BUDGET:
            raise ValueError('ledger exceeds $3000 budget')
        # This version supports only a zero-start baseline; it cannot derive shares from USD amounts.
        if fills or pending or filled != 0 or reserved != 0:
            write_status('BLOCKED', 'Nonempty ledger: share-level reconciliation not yet implemented.')
            return
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        write_status('BLOCKED', f'Local ledger invalid or unavailable ({type(e).__name__}); no balance query performed.')
        return

    cmd = ['kiwoomcli', 'overseas', 'accounts', 'balance', '--profile', args.profile,
           '--format', 'json']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        write_status('BLOCKED', 'Broker balance command failed or timed out (details redacted).')
        return
    if proc.returncode != 0:
        write_status('BLOCKED', 'Broker balance command returned an error (details redacted).')
        return
    try:
        result = json.loads(proc.stdout)
        if not isinstance(result, dict) or result.get('return_code') != 0:
            raise ValueError('API return code not zero')
        records = result.get('result_list')
        if not isinstance(records, list):
            raise ValueError('result_list missing or not a list')
        qty = {s: Decimal(0) for s in SYMBOLS}
        for row in records:
            if not isinstance(row, dict):
                raise ValueError('unexpected balance record')
            code = row.get('stk_cd')
            if not isinstance(code, str) or not code.strip():
                raise ValueError('missing ticker code in a balance record')
            ticker = code.strip().upper()
            if ticker in qty:
                if 'qty' not in row:
                    raise ValueError('missing qty for target ticker')
                qty[ticker] += dec(row['qty'])
        summary = {s: ('ZERO_SHARES' if qty[s] == 0 else 'NONZERO_SHARES') for s in SYMBOLS}
        if any(qty[s] != 0 for s in SYMBOLS):
            write_status('BLOCKED', 'Broker holds target ticker shares but zero-start local ledger has no fills.', summary)
        else:
            write_status('REVIEW_ONLY', 'All three target tickers have zero shares in current broker balance; local ledger zero-start agrees on holdings only.', summary)
    except (ValueError, TypeError, InvalidOperation, json.JSONDecodeError):
        write_status('BLOCKED', 'Broker balance JSON or required fields invalid (details redacted).')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    check = sub.add_parser('check')
    check.add_argument('--profile', default='quant_bin')
    check.add_argument('--timeout', type=int, default=30)
    check.add_argument('--confirm-real-read', action='store_true')
    args = parser.parse_args()
    if args.timeout < 1 or args.timeout > 120:
        parser.error('--timeout must be between 1 and 120')
    run(args)
