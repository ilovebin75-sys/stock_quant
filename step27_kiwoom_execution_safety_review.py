#!/usr/bin/env python3
"""STEP27: offline-only safety review. No broker commands, no orders.

Market hours are indicative, not a full exchange holiday/early-close calendar.
Cumulative fills, quote timestamps and broker open orders are NOT verified.
"""
import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path('step23_kiwoom_results')
PREVIEW = BASE / 'local_order_preview_SENSITIVE.csv'
REPORT = BASE / 'step27_status_redacted.json'
CAP = Decimal('3000')
SYMBOLS = {'TSLA', 'NVDA', 'QQQ'}


def decimal(value, name):
    try:
        v = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError, TypeError) as e:
        raise ValueError(f'{name}: invalid number') from e
    if not v.is_finite() or v < 0:
        raise ValueError(f'{name}: negative or non-finite value')
    return v


def load_status(path, name, max_age_minutes, now):
    if not path.is_file():
        raise ValueError(f'{name} status missing; rerun earlier step')
    if path.is_symlink():
        raise ValueError(f'{name} status symlink not accepted')
    if now.timestamp() - path.stat().st_mtime > max_age_minutes * 60 or path.stat().st_mtime > now.timestamp() + 60:
        raise ValueError(f'{name} status file older than {max_age_minutes} minutes or future-dated')
    with path.open(encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get('status') != 'REVIEW_ONLY':
        raise ValueError(f'{name} status not REVIEW_ONLY')
    stamp = data.get('checked_utc')
    if not isinstance(stamp, str):
        raise ValueError(f'{name} checked_utc missing')
    try:
        checked = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except ValueError as e:
        raise ValueError(f'{name} checked_utc invalid') from e
    if checked.tzinfo is None:
        raise ValueError(f'{name} checked_utc has no timezone')
    age = (now - checked.astimezone(timezone.utc)).total_seconds()
    if age < -60 or age > max_age_minutes * 60:
        raise ValueError(f'{name} check is older than {max_age_minutes} minutes or future-dated')
    if data.get('broker_orders_sent') is not False or data.get('live_execution_approved') is not False:
        raise ValueError(f'{name} status has unexpected order/approval flags')
    return data


def main():
    p = argparse.ArgumentParser(description='STEP27 offline safety review; NO API calls and NO orders')
    p.add_argument('action', choices=['check'])
    p.add_argument('--max-age-minutes', type=int, default=15)
    args = p.parse_args()
    if not 1 <= args.max_age_minutes <= 60:
        p.error('max-age-minutes must be between 1 and 60')
    now = datetime.now(timezone.utc)
    eastern = now.astimezone(ZoneInfo('America/New_York'))
    regular_clock_window = eastern.weekday() < 5 and time(9, 30) <= eastern.time() < time(16, 0)
    report = {
        'checked_utc': now.isoformat(), 'status': 'BLOCKED',
        'broker_orders_sent': False, 'order_submission_enabled': False,
        'live_execution_approved': False, 'budget_cap_usd': '3000',
        'sell_existing_holdings_allowed': False,
        'us_eastern_weekday_regular_clock_window': regular_clock_window,
        'exchange_holiday_and_early_close_verified': False,
        'quote_timestamp_freshness_verified': False,
        'cumulative_broker_fills_reconciled': False,
        'duplicate_broker_orders_reconciled': False,
        'blocking_reasons': [],
        'warnings': [
            'Regular-hours clock check does not verify US exchange holidays or early closes.',
            'Broker quote timestamp timezone and intraday freshness are not established.',
            'Broker cumulative fills and persistent budget ledger are not reconciled.',
            'STEP27 is an offline review, NEVER an approval to place orders.'
        ]
    }
    try:
        if (BASE / 'STOP_AUTOTRADING').exists():
            raise ValueError('Emergency STOP file exists')
        if not regular_clock_window:
            raise ValueError('Outside US Eastern weekday 09:30-16:00 regular clock window')
        prior = load_status(BASE / 'step26_status_redacted.json', 'STEP26', args.max_age_minutes, now)
        if prior.get('orderbook_fields_read') is not True or prior.get('timestamp_freshness_verified') is not False:
            raise ValueError('STEP26 fields/limitations unexpected')
        if set(prior.get('symbols_checked', [])) != SYMBOLS:
            raise ValueError('STEP26 symbol coverage mismatch')
        if not PREVIEW.is_file() or PREVIEW.is_symlink():
            raise ValueError('STEP23 preview missing or symlink')
        if now.timestamp() - PREVIEW.stat().st_mtime > 24 * 3600 or PREVIEW.stat().st_mtime > now.timestamp() + 60:
            raise ValueError('STEP23 preview older than 24 hours or future-dated')
        with PREVIEW.open(newline='', encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        if len(rows) != 3 or {r.get('Symbol') for r in rows} != SYMBOLS:
            raise ValueError('STEP23 preview must contain TSLA/NVDA/QQQ exactly once')
        weight_total = Decimal('0')
        positive = 0
        for r in rows:
            if r.get('Action') != 'BUY_PREVIEW_ONLY' or decimal(r.get('Proposed_Sell_Shares'), 'sell shares') != 0:
                raise ValueError('Sell or non-preview action detected')
            shares = decimal(r.get('Proposed_Buy_Shares'), 'buy shares')
            if shares != shares.to_integral_value() or shares > 100:
                raise ValueError('Invalid proposed buy quantity')
            positive += int(shares > 0)
            w = decimal(r.get('Target_Weight'), 'target weight')
            if w > 1:
                raise ValueError('Weight exceeds 100%')
            weight_total += w
        if weight_total > Decimal('1.00001') or positive == 0:
            raise ValueError('Invalid total weight or no proposed shares')
        # No persistent order ledger or broker fills: no claim of reconciliation.
        report['status'] = 'REVIEW_ONLY'
        report['offline_preview_checked'] = True
        report['indicative_symbols_with_buy'] = positive
        print('STEP27: REVIEW_ONLY')
        print('Offline preview, prior STEP26 result, and US weekday regular-hours clock checked.')
        print('Holiday calendar, intraday quote freshness, cumulative fills and duplicate broker orders NOT verified.')
        print('Execution NOT approved; NO broker calls or orders sent.')
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as e:
        report['blocking_reasons'].append(str(e))
        print('STEP27: BLOCKED')
        print('BLOCKED:', e)
        print('No broker calls or orders sent.')
    finally:
        BASE.mkdir(parents=True, exist_ok=True)
        tmp = REPORT.with_suffix('.json.tmp')
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, REPORT)
        print('Status:', REPORT)
    return 0 if report['status'] == 'REVIEW_ONLY' else 2

if __name__ == '__main__':
    sys.exit(main())
