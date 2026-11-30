#!/usr/bin/env python3
"""V190 read-only pretrade evidence audit; never sends orders or modifies production DB."""
import argparse, json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from session_gate_v189 import evaluate_v189
from live_gate_v188 import run_live

NY=ZoneInfo('America/New_York')

def check(base):
    result=evaluate_v189(base)
    reasons=list(result['blocking_reasons'])
    try:
        observed=datetime.fromisoformat(result['capture_ended_new_york']).astimezone(NY)
        expected=observed.strftime('%Y%m%d')
        if result.get('cash_d0_date')!=expected: reasons.append('CASH_D0_DATE_NOT_CAPTURE_DATE')
        if result.get('quote_date')!=expected: reasons.append('QUOTE_DATE_NOT_CAPTURE_DATE')
        cash=Decimal(str(result['cash_d0_usd']))
        ask=Decimal(str(result['quote_ask_usd']))
        if not cash.is_finite() or not ask.is_finite() or cash<0 or ask<=0:
            reasons.append('INVALID_CASH_OR_ASK')
        elif cash<ask: reasons.append('D0_CASH_BELOW_ONE_SHARE_ASK')
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
        reasons.append('PRETRADE_DATA_UNPARSEABLE')
    # No authenticated broker timestamp, settlement provenance, LOC cutoff, ACK or execution IDs.
    reasons.extend(['SETTLED_CASH_PROVENANCE_UNAUTHENTICATED',
                    'QUOTE_TIMESTAMP_TIMEZONE_UNAUTHENTICATED',
                    'BROKER_LOC_CUTOFF_NOT_AUTHENTICATED',
                    'BROKER_LOC_ACCEPTANCE_UNVERIFIED',
                    'NEW_ORDER_ACK_UNAUTHENTICATED',
                    'EXECUTION_LEVEL_FILLS_UNAUTHENTICATED'])
    return {**result,'status':'V190_LIVE_READONLY_EVIDENCE_AUDIT_COMPLETED',
            'blocking_reasons':list(dict.fromkeys(reasons)),
            'broker_orders_sent':0,'real_journal_written':False,
            'real_checkpoint_written':False,'live_orders_enabled':False,
            'safe_to_enable_live_orders':False,
            'loc_cutoff_verified':False,'broker_ack_authenticated':False,
            'execution_level_fills_authenticated':False}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--capture-v190',action='store_true',required=True)
    p.parse_args()
    try: out=check(run_live())
    except Exception as e:
        out={'status':'V190_BLOCKED','error_type':type(e).__name__,
             'blocking_reasons':['READONLY_CAPTURE_FAILED'],
             'broker_orders_sent':0,'live_orders_enabled':False,
             'safe_to_enable_live_orders':False}
    print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
