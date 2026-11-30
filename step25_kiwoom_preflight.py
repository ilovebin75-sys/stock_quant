#!/usr/bin/env python3
"""STEP25 read-only broker preflight. Never places orders.

Reads STEP23 preview, reruns STEP24 offline checks, refreshes broker USD cash
and open orders. Does not assume any undocumented market quote command.
Always REVIEW_ONLY or BLOCKED, never authorizes order placement.
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path('step23_kiwoom_results')
PREVIEW = BASE / 'local_order_preview_SENSITIVE.csv'
READY = BASE / 'readiness_redacted.json'
STATUS = BASE / 'step25_status_redacted.json'
STOP = BASE / 'STOP_AUTOTRADING'
LEDGER = BASE / 'step24_budget_ledger_PRIVATE.json'
CAP = Decimal('3000')
NO_ORDERS = '571758'


def dec(v, field):
    try:
        n = Decimal(str(v).strip().replace(',', ''))
    except (InvalidOperation, ValueError, TypeError) as e:
        raise ValueError(f'{field}: invalid numeric data') from e
    if not n.is_finite() or n < 0:
        raise ValueError(f'{field}: negative/non-finite')
    return n


def read_json(path):
    with path.open(encoding='utf-8') as f:
        x = json.load(f)
    if not isinstance(x, dict):
        raise ValueError(f'{path.name}: expected JSON object')
    return x


def broker(kind, profile, timeout):
    cmd = ['kiwoomcli', 'overseas', 'accounts', kind, '--profile', profile, '--format', 'json']
    p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)
    if p.returncode:
        msg = p.stdout + '\n' + p.stderr
        if kind == 'open-orders' and re.search(r'(?<!\d)571758(?!\d)', msg) and '미체결내역이 없습니다' in msg:
            return [], 'confirmed_no_open_orders'
        raise ValueError(f'{kind}: broker returned error (exit={p.returncode}); inspect privately')
    try:
        obj = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise ValueError(f'{kind}: non-JSON response') from e
    if isinstance(obj, dict):
        if str(obj.get('return_code', '0')) not in ('0', '00') or obj.get('success') is False:
            raise ValueError(f'{kind}: API returned unsuccessful status')
    return obj, 'response_received'


def empty_orders(obj):
    if isinstance(obj, list):
        return len(obj) == 0
    if isinstance(obj, dict):
        # A dict with no recognized order-list field is NOT proof of no orders.
        for k in ('result_list', 'orders'):
            if k in obj:
                return isinstance(obj[k], list) and len(obj[k]) == 0
    return False


def report(obj):
    BASE.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix('.json.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATUS)


def main():
    p = argparse.ArgumentParser(description='STEP25 read-only Kiwoom cash/open-order recheck; NEVER sends orders')
    p.add_argument('action', choices=['check', 'help-quotes'])
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--timeout', type=int, default=30)
    args = p.parse_args()
    if args.action == 'help-quotes':
        print('Quote command not assumed. Inspect locally: kiwoomcli overseas --help')
        print('Share only quote command names/help, never credentials or raw account responses.')
        return 0
    if not args.confirm_real_read:
        p.error('Real account READ-ONLY calls require --confirm-real-read')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', args.profile):
        p.error('Invalid profile alias')
    if not (5 <= args.timeout <= 120):
        p.error('Timeout must be between 5 and 120 seconds')
    if not shutil.which('kiwoomcli'):
        p.error('kiwoomcli not in PATH; run export PATH="$HOME/.local/bin:$PATH"')

    result = {'checked_utc': datetime.now(timezone.utc).isoformat(),
              'profile_alias': args.profile, 'status': 'BLOCKED',
              'real_order_execution_enabled': False, 'broker_orders_sent': False,
              'live_quote_verified': False, 'broker_cash_rechecked': False,
              'broker_open_orders_rechecked': False, 'budget_cap_usd': '3000',
              'blocking_reasons': []}
    issues = result['blocking_reasons']
    try:
        if STOP.exists():
            raise ValueError('Emergency STOP file is present')
        if not PREVIEW.exists() or not READY.exists():
            raise ValueError('STEP23 preview or readiness file missing')
        ready = read_json(READY)
        if ready.get('profile_alias') != args.profile or ready.get('mode') != 'buy_only_separate_budget':
            raise ValueError('STEP23 profile/mode mismatch')
        if ready.get('order_submission_enabled') is not False or ready.get('read_only') is not True:
            raise ValueError('STEP23 read-only flags invalid')
        if dec(ready.get('requested_budget_usd'), 'budget') != CAP:
            raise ValueError('STEP23 budget must equal $3000')
        with PREVIEW.open(newline='', encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        if len(rows) != 3 or {r.get('Symbol') for r in rows} != {'TSLA', 'NVDA', 'QQQ'}:
            raise ValueError('STEP23 preview symbols invalid')
        estimated = Decimal('0')
        buy_count = 0
        for row in rows:
            q = dec(row.get('Proposed_Buy_Shares'), 'buy shares')
            s = dec(row.get('Proposed_Sell_Shares'), 'sell shares')
            cost = dec(row.get('Estimated_Cost_With_Fee_USD'), 'estimated cost')
            if q != q.to_integral_value() or q > 100 or s != 0 or row.get('Action') != 'BUY_PREVIEW_ONLY':
                raise ValueError('Preview quantity/action invalid')
            if (q == 0) != (cost == 0):
                raise ValueError('Preview quantity/cost mismatch')
            buy_count += int(q)
            estimated += cost
        if buy_count == 0 or estimated > CAP:
            raise ValueError('Preview has no buys or exceeds budget cap')
        # Rerun STEP24, including STOP, age and ledger checks. Never reserve.
        step24 = Path(__file__).with_name('step24_kiwoom_safety_gate.py')
        if not step24.exists():
            raise ValueError('STEP24 script missing beside STEP25')
        audit = subprocess.run([sys.executable, str(step24), 'check'], capture_output=True, text=True,
                               timeout=args.timeout, check=False)
        if audit.returncode != 0:
            raise ValueError('STEP24 offline safety check failed; run STEP24 check for details')
        # Validate STEP24 report too, not only its process exit.
        step24_report = read_json(BASE / 'step24_status_redacted.json')
        if step24_report.get('status') != 'REVIEW_ONLY':
            raise ValueError('STEP24 report is not REVIEW_ONLY')
        if LEDGER.exists():
            ledger = read_json(LEDGER)
            reservations = ledger.get('reservations')
            if not isinstance(reservations, list):
                raise ValueError('Invalid STEP24 ledger')
            reserved = sum((dec(x['estimated_cost_usd'], 'reserved cost') for x in reservations), Decimal('0'))
            if reserved + estimated > CAP:
                raise ValueError('Local reservations plus new preview exceed $3000')
        cash, _ = broker('cash', args.profile, args.timeout)
        if not isinstance(cash, dict) or not isinstance(cash.get('result_list'), list):
            raise ValueError('Invalid broker cash response')
        usd = [x for x in cash['result_list'] if isinstance(x, dict) and
               str(x.get('crnc_code', '')).strip().upper() == 'USD']
        if len(usd) != 1:
            raise ValueError('Expected exactly one USD cash row')
        available = dec(usd[0].get('fc_ord_alowa'), 'USD orderable cash')
        result['broker_cash_rechecked'] = True
        if available < estimated:
            raise ValueError('Fresh USD orderable cash below estimated preview cost')
        orders, state = broker('open-orders', args.profile, args.timeout)
        if state != 'confirmed_no_open_orders' and not empty_orders(orders):
            raise ValueError('Cannot confirm zero open orders (or open orders exist)')
        result['broker_open_orders_rechecked'] = True
        # Explicitly NOT approved for execution: no verified live bid/ask or reconciled fills.
        result['status'] = 'REVIEW_ONLY'
        result['requires_live_quotes'] = True
        result['requires_broker_fill_reconciliation'] = True
        print('STEP25: REVIEW_ONLY')
        print('Fresh USD buying power covers historical-price estimate; no open orders confirmed.')
        print('Live US quote/ask NOT verified; execution NOT approved.')
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as e:
        issues.append(str(e))
        print('STEP25: BLOCKED')
        print('BLOCKED:', str(e))
    finally:
        report(result)
        print('Status:', STATUS)
        print('No broker orders sent.')
    return 0 if result['status'] == 'REVIEW_ONLY' else 2


if __name__ == '__main__':
    sys.exit(main())
