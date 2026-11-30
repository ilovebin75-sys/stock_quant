#!/usr/bin/env python3
"""V191 fail-closed read-only evidence audit. No order transport or DB writes."""
import argparse
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from pretrade_evidence_v190 import check as check_v190
from live_gate_v188 import run_live

NY = ZoneInfo('America/New_York')
REQUIRED = (
    'settled_cash_provenance', 'quote_timestamp_timezone',
    'broker_loc_cutoff', 'broker_loc_acceptance',
    'new_order_ack', 'execution_level_fills',
)

def audit(base):
    out = check_v190(base)
    reasons = list(out['blocking_reasons'])
    evidence = {k: {'authenticated': False, 'source': None} for k in REQUIRED}
    try:
        captured = datetime.fromisoformat(out['capture_ended_new_york'])
        if captured.tzinfo is None:
            raise ValueError('naive timestamp')
        captured = captured.astimezone(NY)
        if out.get('cash_d0_date') != captured.strftime('%Y%m%d'):
            reasons.append('CASH_DATE_MISMATCH')
        if out.get('quote_date') != captured.strftime('%Y%m%d'):
            reasons.append('QUOTE_DATE_MISMATCH')
        cash = Decimal(str(out['cash_d0_usd']))
        ask = Decimal(str(out['quote_ask_usd']))
        if not cash.is_finite() or not ask.is_finite() or cash < 0 or ask <= 0:
            reasons.append('INVALID_USD_AMOUNT')
        elif cash < ask:
            reasons.append('INSUFFICIENT_D0_CASH_FOR_ONE_SHARE')
    except (KeyError, ValueError, TypeError, InvalidOperation, OverflowError):
        reasons.append('EVIDENCE_INPUT_INVALID')
    # Never infer authentication from apparent timestamp agreement or a CLI dry run.
    return {
        'status': 'V191_LIVE_READONLY_EVIDENCE_MATRIX_COMPLETED',
        'capture_ended_new_york': out.get('capture_ended_new_york'),
        'cash_d0_date': out.get('cash_d0_date'),
        'cash_d0_usd': out.get('cash_d0_usd'),
        'quote_date': out.get('quote_date'),
        'quote_ask_usd': out.get('quote_ask_usd'),
        'open_orders_status': out.get('open_orders_status'),
        'required_authenticated_evidence': evidence,
        'blocking_reasons': list(dict.fromkeys(reasons)),
        'broker_orders_sent': 0,
        'real_journal_written': False,
        'real_checkpoint_written': False,
        'live_orders_enabled': False,
        'safe_to_enable_live_orders': False,
    }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--capture-v191', action='store_true', required=True)
    parser.parse_args()
    try:
        result = audit(run_live())
    except Exception as exc:
        result = {'status': 'V191_BLOCKED', 'error_type': type(exc).__name__,
                  'blocking_reasons': ['READONLY_CAPTURE_FAILED'],
                  'broker_orders_sent': 0, 'real_journal_written': False,
                  'real_checkpoint_written': False, 'live_orders_enabled': False,
                  'safe_to_enable_live_orders': False}
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
