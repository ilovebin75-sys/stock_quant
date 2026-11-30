#!/usr/bin/env python3
"""STEP 92: read-only broker preflight + independent candidate audit.

NO broker order submission, NO approval mechanism, NO --confirm order command.
Requires step88_integrated_live_preflight.py in current directory.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path('step23_kiwoom_results')
SOURCE = ROOT / 'step88_integrated_preflight_redacted.json'
DEST = ROOT / 'step92_handoff_audit_redacted.json'
SYMS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('0.257'), 'NVDA': Decimal('0.293'), 'QQQ': Decimal('0.450')}
BUDGET = Decimal('3000')
FEE = Decimal('0.0025')  # user-attested assumption, NOT independently verified
NY = ZoneInfo('America/New_York')


def D(x):
    try:
        v = Decimal(str(x))
        if not v.is_finite():
            raise ValueError('nonfinite')
        return v
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('invalid_decimal')


def audit(source, now=None):
    now = now or datetime.now(NY)
    reasons = []
    gates = {}
    if source.get('mode') != 'READ_ONLY_NO_ORDER_CODE' or source.get('orders_sent') != 0:
        reasons.append('SOURCE_NOT_READ_ONLY')
    if source.get('approval_granted') is not False:
        reasons.append('SOURCE_APPROVAL_NOT_FALSE')
    try:
        checked = datetime.fromisoformat(source['ny_checked'])
        age = (now - checked).total_seconds()
        gates['snapshot_age_0_to_90s'] = 0 <= age <= 90
    except (KeyError, TypeError, ValueError):
        age = None
        gates['snapshot_age_0_to_90s'] = False
    if not gates['snapshot_age_0_to_90s']:
        reasons.append('SNAPSHOT_STALE_OR_INVALID')
    sg = source.get('gates', {})
    required_read = ('holdings_valid', 'targets_flat', 'cash_at_least_budget',
                     'open_orders_clear', 'fills_today_clear', 'local_guard_empty',
                     'all_quotes_fresh', 'candidate_exists')
    for key in required_read:
        gates[key] = sg.get(key) is True
        if not gates[key]:
            reasons.append('READ_GATE_' + key.upper())
    # A time window check is not a holiday/early-close calendar verification.
    gates['regular_session_time_only'] = sg.get('weekday_regular_session_window') is True
    gates['exchange_calendar_verified'] = False
    gates['fee_broker_verified'] = False
    gates['historical_reconciliation_verified'] = False
    gates['broker_order_schema_verified'] = False
    gates['broker_idempotency_verified'] = False
    gates['strategy_engine_parity_verified'] = False
    gates['explicit_live_order_approval'] = False
    gates['execution_enabled'] = False
    if not gates['regular_session_time_only']:
        reasons.append('OUTSIDE_REGULAR_SESSION_TIME')
    for key in ('exchange_calendar_verified', 'fee_broker_verified',
                'historical_reconciliation_verified', 'broker_order_schema_verified',
                'broker_idempotency_verified', 'strategy_engine_parity_verified',
                'explicit_live_order_approval', 'execution_enabled'):
        reasons.append('UNVERIFIED_' + key.upper())
    candidate = source.get('candidate')
    verified = None
    if isinstance(candidate, dict):
        try:
            qs = candidate['qty']
            if set(qs) != set(SYMS) or any(type(qs[s]) is not int or qs[s] < 0 for s in SYMS):
                raise ValueError('invalid_quantities')
            quotes = source['quotes']
            prices = {s: D(quotes[s]['ask']) for s in SYMS}
            if any(prices[s] <= 0 or quotes[s].get('fresh') is not True for s in SYMS):
                raise ValueError('invalid_quotes')
            gross = sum((prices[s] * qs[s] for s in SYMS), Decimal('0'))
            if gross <= 0:
                raise ValueError('zero_gross')
            weights = {s: prices[s] * qs[s] / gross for s in SYMS}
            fee = (gross * FEE).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            total = gross + fee
            # Extra cushion for fee rounding or minimum fee not yet independently verified.
            caps = all(weights[s] <= Decimal('.45') for s in SYMS)
            budget_ok = total <= BUDGET and total <= D(source['usd_orderable'])
            totals_match = (abs(gross - D(candidate['gross_usd'])) <= Decimal('.005')
                            and fee == D(candidate['estimated_fee_usd'])
                            and abs(total - D(candidate['estimated_total_usd'])) <= Decimal('.005'))
            gates['independent_arithmetic'] = totals_match
            gates['allocation_cap_45pct'] = caps
            gates['fee_inclusive_budget'] = budget_ok
            verified = {'qty': qs, 'ask_reference_usd': {s: str(prices[s]) for s in SYMS},
                        'gross_usd': str(gross.quantize(Decimal('.01'))),
                        'estimated_fee_usd': str(fee),
                        'estimated_total_usd': str(total.quantize(Decimal('.01'))),
                        'allocation_pct': {s: str((weights[s]*100).quantize(Decimal('.01'))) for s in SYMS},
                        'weight_error_squared': str(sum((weights[s]-TARGET[s])**2 for s in SYMS))}
            for k in ('independent_arithmetic', 'allocation_cap_45pct', 'fee_inclusive_budget'):
                if not gates[k]:
                    reasons.append('CANDIDATE_' + k.upper())
        except (KeyError, TypeError, ValueError, ArithmeticError):
            reasons.append('CANDIDATE_PARSE_FAILED')
    else:
        reasons.append('CANDIDATE_MISSING')
    fingerprint = None
    if verified is not None:
        canonical = json.dumps({'ny_checked': source.get('ny_checked'), 'candidate': verified},
                               ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
    return {'step': 'STEP92', 'mode': 'READ_ONLY_AUDIT', 'checked_ny': now.isoformat(),
            'source_checked_ny': source.get('ny_checked'), 'source_age_seconds': age,
            'candidate_reference_only': verified, 'candidate_fingerprint': fingerprint,
            'gates': gates, 'blocking_reasons': sorted(set(reasons)),
            'overall': 'BLOCKED', 'orders_sent': 0, 'approval_granted': False,
            'note': 'Fingerprint is NOT an approval. No buy/sell commands exist.'}


def self_test():
    now = datetime(2026, 11, 3, 10, 0, tzinfo=NY)
    base = {'mode': 'READ_ONLY_NO_ORDER_CODE', 'orders_sent': 0, 'approval_granted': False,
            'ny_checked': now.isoformat(), 'usd_orderable': '3028.69',
            'gates': {k: True for k in ('holdings_valid', 'targets_flat', 'cash_at_least_budget',
                     'open_orders_clear', 'fills_today_clear', 'local_guard_empty',
                     'all_quotes_fresh', 'candidate_exists', 'weekday_regular_session_window')},
            'quotes': {'TSLA': {'ask': '400', 'fresh': True}, 'NVDA': {'ask': '200', 'fresh': True},
                       'QQQ': {'ask': '680', 'fresh': True}},
            'candidate': {'qty': {'TSLA': 1, 'NVDA': 3, 'QQQ': 1}, 'gross_usd': '1680.00',
                          'estimated_fee_usd': '4.20', 'estimated_total_usd': '1684.20'}}
    r = audit(base, now)
    assert r['gates']['independent_arithmetic']
    assert r['gates']['fee_inclusive_budget']
    assert r['gates']['allocation_cap_45pct']
    assert r['overall'] == 'BLOCKED' and r['orders_sent'] == 0
    base['candidate']['estimated_total_usd'] = '1000'
    assert not audit(base, now)['gates']['independent_arithmetic']
    base['candidate']['estimated_total_usd'] = '1684.20'
    assert not audit(base, datetime(2026, 11, 3, 10, 3, tzinfo=NY))['gates']['snapshot_age_0_to_90s']
    print('STEP92 SELF-TEST PASS: arithmetic, fee budget, cap, mismatch blocking, stale blocking; NO ORDERS')


def main():
    ap = argparse.ArgumentParser(description='STEP92 read-only handoff audit. NO order execution.')
    ap.add_argument('action', choices=['check', 'self-test'])
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--confirm-real-read', action='store_true')
    args = ap.parse_args()
    if args.action == 'self-test':
        self_test()
        return
    if not args.confirm_real_read:
        ap.error('check requires --confirm-real-read; account read permission only')
    step88 = Path('step88_integrated_live_preflight.py')
    if not step88.is_file():
        ap.error('step88_integrated_live_preflight.py missing in current directory')
    # Explicit allowlist of read-only preflight script and arguments. Never invoke order commands.
    proc = subprocess.run([sys.executable, str(step88), 'check', '--profile', args.profile,
                           '--confirm-real-read'], capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        print('STEP92 BLOCKED: STEP88_READ_FAILED; no orders sent')
        sys.exit(2)
    try:
        data = json.loads(SOURCE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        print('STEP92 BLOCKED: STEP88_REPORT_UNREADABLE; no orders sent')
        sys.exit(2)
    result = audit(data)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP92: READ-ONLY ORDER HANDOFF AUDIT — LIVE EXECUTION BLOCKED')
    print('NY:', result['checked_ny'])
    print('Reference candidate:', json.dumps(result['candidate_reference_only'], ensure_ascii=False))
    print('Arithmetic:', result['gates'].get('independent_arithmetic', False),
          '| budget:', result['gates'].get('fee_inclusive_budget', False),
          '| cap:', result['gates'].get('allocation_cap_45pct', False))
    print('Blocking reasons:', ', '.join(result['blocking_reasons']))
    print('Report:', DEST)
    print('NO APPROVAL. NO BUY/SELL COMMANDS. NO ORDERS SENT.')

if __name__ == '__main__':
    main()
