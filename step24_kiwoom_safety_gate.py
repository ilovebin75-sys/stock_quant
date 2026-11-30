#!/usr/bin/env python3
"""STEP24: local, READ-ONLY safety gate for STEP23 v3 buy-only preview.

Never sends broker orders. A PASS is permission to REVIEW, not to execute.
The $3000 cap is a conservative reservation ledger; no broker fills are assumed.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import datetime, timezone, date
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path('step23_kiwoom_results')
PREVIEW = BASE / 'local_order_preview_SENSITIVE.csv'
READINESS = BASE / 'readiness_redacted.json'
STATE = BASE / 'step24_budget_ledger_PRIVATE.json'
STOP = BASE / 'STOP_AUTOTRADING'
REPORT = BASE / 'step24_status_redacted.json'
SYMBOLS = {'TSLA', 'NVDA', 'QQQ'}
CAP = Decimal('3000')


def amount(x, name):
    try:
        d = Decimal(str(x).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f'{name}: invalid numeric field')
    if not d.is_finite() or d < 0:
        raise ValueError(f'{name}: invalid nonnegative number')
    return d


def load_json(path):
    with path.open(encoding='utf-8') as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise ValueError(f'{path.name}: expected JSON object')
    return obj


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        if tmp.exists():
            tmp.unlink()


def inspect():
    issues = []
    info = {'checked_utc': datetime.now(timezone.utc).isoformat(),
            'broker_orders_sent': False, 'real_order_execution_enabled': False,
            'live_quote_verified': False, 'broker_open_orders_rechecked': False,
            'status': 'BLOCKED'}
    if STOP.exists():
        issues.append('Emergency STOP file present')
    if not PREVIEW.is_file() or not READINESS.is_file():
        issues.append('STEP23 v3 preview/readiness file missing')
        return info, issues, None
    readiness = load_json(READINESS)
    if readiness.get('profile_alias') != 'quant_bin':
        issues.append('Unexpected account profile')
    if readiness.get('mode') != 'buy_only_separate_budget' or readiness.get('read_only') is not True or readiness.get('order_submission_enabled') is not False:
        issues.append('STEP23 read-only mode not verified')
    if readiness.get('open_orders_status') != 'confirmed_no_open_orders':
        issues.append('STEP23 did not confirm zero open orders')
    if readiness.get('usd_cash_row_validated') is not True:
        issues.append('USD cash validation missing')
    if amount(readiness.get('requested_budget_usd'), 'requested budget') != CAP:
        issues.append('Budget differs from fixed $3000 cap')
    if readiness.get('quote_is_not_live') is not True:
        issues.append('Unexpected price source flag')
    try:
        generated = datetime.fromisoformat(readiness['generated_utc'].replace('Z', '+00:00'))
        if generated.tzinfo is None:
            raise ValueError('missing timezone')
        hours = (datetime.now(timezone.utc) - generated.astimezone(timezone.utc)).total_seconds() / 3600
        if hours < -0.05 or hours > 24:
            issues.append('STEP23 account snapshot older than 24 hours or future-dated')
    except (KeyError, ValueError, TypeError):
        issues.append('Invalid STEP23 generation timestamp')
    try:
        price_day = date.fromisoformat(readiness['price_date'])
        age = (datetime.now(timezone.utc).date() - price_day).days
        if age < 0 or age > 5:
            issues.append('Reference price older than five calendar days')
    except (KeyError, ValueError, TypeError):
        issues.append('Invalid reference price date')
    with PREVIEW.open(newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 3 or {r.get('Symbol') for r in rows} != SYMBOLS:
        issues.append('Expected exactly TSLA, NVDA, QQQ')
    total = Decimal('0')
    shares = 0
    for r in rows:
        if r.get('Action') != 'BUY_PREVIEW_ONLY':
            issues.append('Unexpected action')
        q = amount(r.get('Proposed_Buy_Shares'), 'buy shares')
        s = amount(r.get('Proposed_Sell_Shares'), 'sell shares')
        p = amount(r.get('Reference_Close_USD'), 'reference price')
        c = amount(r.get('Estimated_Cost_With_Fee_USD'), 'estimated cost')
        if q != q.to_integral_value() or q > 100 or s != 0 or p <= 0:
            issues.append('Invalid quantity or price; sell forbidden')
        if q > 0 and c <= 0:
            issues.append('Nonzero buy with zero estimated cost')
        if q == 0 and c != 0:
            issues.append('Zero buy with nonzero cost')
        total += c
        shares += int(q)
    if total > CAP:
        issues.append('Estimated cost exceeds $3000')
    if shares == 0:
        issues.append('No shares in preview')
    info['estimated_cost_band'] = 'within_cap' if total <= CAP else 'over_cap'
    # Hash the preview bytes but do not publish the hash; the private ledger stores it.
    fingerprint = hashlib.sha256(PREVIEW.read_bytes() + READINESS.read_bytes()).hexdigest()
    return info, issues, (fingerprint, total)


def main():
    p = argparse.ArgumentParser(description='STEP24 offline safety gate; never submits broker orders')
    p.add_argument('action', choices=['check', 'reserve', 'status', 'stop', 'resume'])
    p.add_argument('--confirm-reserve', action='store_true', help='Record local budget reservation (NOT a broker order)')
    args = p.parse_args()
    BASE.mkdir(exist_ok=True)
    if args.action == 'stop':
        write_private(STOP, {'created_utc': datetime.now(timezone.utc).isoformat()})
        print('STOP enabled. No orders sent.')
        return 0
    if args.action == 'resume':
        print('STOP removal is manual: inspect account/orders first, then rm step23_kiwoom_results/STOP_AUTOTRADING')
        return 0
    if args.action == 'status':
        print('STOP:', 'ON' if STOP.exists() else 'OFF')
        print('Budget ledger:', 'present' if STATE.exists() else 'absent')
        print('No broker order capability in STEP24.')
        return 0
    try:
        info, issues, plan = inspect()
        ledger = load_json(STATE) if STATE.exists() else {'cap_usd': str(CAP), 'reservations': []}
        if amount(ledger.get('cap_usd'), 'ledger cap') != CAP or not isinstance(ledger.get('reservations'), list):
            issues.append('Invalid private budget ledger')
        reserved = Decimal('0')
        seen = set()
        for r in ledger.get('reservations', []):
            reserved += amount(r['estimated_cost_usd'], 'ledger reservation')
            if r['fingerprint'] in seen:
                issues.append('Duplicate reservation in ledger')
            seen.add(r['fingerprint'])
        if reserved > CAP:
            issues.append('Private ledger already exceeds $3000 cap')
        if plan:
            fingerprint, cost = plan
            if fingerprint in seen:
                issues.append('Duplicate preview: already reserved')
            if reserved + cost > CAP:
                issues.append('Reserved plus preview cost exceeds $3000')
        # The preview uses historical close prices. This is NEVER order-ready.
        info['status'] = 'REVIEW_ONLY' if not issues else 'BLOCKED'
        info['blocking_reasons'] = issues
        info['budget_cap_usd'] = '3000'
        info['ledger_reservation_count'] = len(ledger.get('reservations', []))
        info['requires_live_quote_and_broker_reconciliation'] = True
        write_private(REPORT, info)
        if args.action == 'reserve':
            if not args.confirm_reserve:
                print('BLOCKED: reserve requires --confirm-reserve (local reservation only)')
                return 2
            if issues or not plan:
                print('BLOCKED: safety checks failed; see step24_status_redacted.json')
                return 2
            fingerprint, cost = plan
            ledger['reservations'].append({'fingerprint': fingerprint, 'estimated_cost_usd': str(cost),
                                           'created_utc': datetime.now(timezone.utc).isoformat(),
                                           'type': 'LOCAL_ESTIMATE_NOT_BROKER_ORDER'})
            write_private(STATE, ledger)
            print('Local reservation recorded; future duplicate plans blocked. No broker orders sent.')
            return 0
        print('STEP24:', info['status'])
        if issues:
            for reason in issues:
                print('BLOCKED:', reason)
        else:
            print('Preview passed OFFLINE checks; NOT approved for real orders.')
        print('Status: step23_kiwoom_results/step24_status_redacted.json')
        print('No broker orders sent.')
        return 2 if issues else 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print('BLOCKED: Invalid input or state:', str(exc), file=sys.stderr)
        print('No broker orders sent.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
