#!/usr/bin/env python3
"""STEP90: three-symbol sequential approval REHEARSAL; broker READS only.
No buy/sell order call or --confirm broker flag exists in this program.
An approval here is a rehearsal acknowledgement, NOT authorization to place a trade.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path('step23_kiwoom_results')
TICKET = BASE / 'step89_unapproved_order_ticket.json'
REPORT = BASE / 'step90_sequential_approval_review.json'
SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
CRITICAL_GATES = ('market_calendar_verified', 'actual_fee_independently_verified',
                  'historical_reconciliation_verified', 'broker_order_schema_verified',
                  'broker_linked_idempotency_verified', 'live_order_approval', 'order_execution_enabled')

def number(value):
    try:
        v = Decimal(str(value))
        if not v.is_finite():
            raise ValueError('nonfinite')
        return v
    except (InvalidOperation, ValueError):
        raise ValueError('invalid number')

def main():
    p = argparse.ArgumentParser(description='STEP90 sequential order approval rehearsal; NO broker orders')
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true', help='Allow READ-ONLY account and quote calls')
    p.add_argument('--review', action='store_true', help='Interactive approval rehearsal, NOT live trade approval')
    args = p.parse_args()
    if not args.confirm_real_read:
        p.error('--confirm-real-read required for broker account READS')
    script = Path('step89_live_order_ticket.py')
    if not script.is_file() or not Path('step88_integrated_live_preflight.py').is_file():
        p.error('STEP88 and STEP89 Python scripts must be in the current folder')
    run = subprocess.run([sys.executable, str(script), '--profile', args.profile,
                          '--confirm-real-read'], capture_output=True, text=True, timeout=260)
    if run.returncode != 0:
        print('BLOCKED: live account/quote read failed; no approval review. Details:', run.stderr[-350:])
        return 2
    try:
        ticket = json.loads(TICKET.read_text(encoding='utf-8'))
        if ticket.get('step') != 89 or ticket.get('execution_enabled') is not False or ticket.get('approval_granted') is not False:
            raise ValueError('unexpected ticket state')
        original_hash = ticket.pop('ticket_sha256')
        canonical = json.dumps(ticket, sort_keys=True, separators=(',', ':'))
        if hashlib.sha256(canonical.encode()).hexdigest() != original_hash:
            raise ValueError('ticket hash mismatch')
        ticket['ticket_sha256'] = original_hash
        now = datetime.now(ZoneInfo('America/New_York'))
        if not now < datetime.fromisoformat(ticket['expires_ny']):
            raise ValueError('ticket expired')
        orders = ticket['orders']
        if not isinstance(orders, list) or [o['symbol'] for o in orders] != [s for s in SYMBOLS if any(x['symbol']==s for x in orders)]:
            raise ValueError('order sequence invalid')
        if len(orders) != 3 or len({o['symbol'] for o in orders}) != 3:
            raise ValueError('expected three distinct symbols')
        if any(o['side'] != 'BUY' or type(o['quantity']) is not int or o['quantity'] <= 0 or number(o['limit_usd']) <= 0 for o in orders):
            raise ValueError('invalid order')
        if number(ticket['total_estimate_usd']) > 3000:
            raise ValueError('strategy budget exceeded')
        unresolved = ticket.get('unresolved_gates', [])
        if not isinstance(unresolved, list):
            raise ValueError('invalid gates')
        report = {'step':90, 'mode':'READ_ONLY_SEQUENTIAL_APPROVAL_REHEARSAL',
                  'ny_checked':now.isoformat(), 'ticket_sha256':original_hash,
                  'orders':[{'symbol':o['symbol'], 'qty':o['quantity'], 'reference_limit_usd':o['limit_usd'],
                             'review_acknowledged':False} for o in orders],
                  'unresolved_gates':unresolved,
                  'critical_gates_not_verified':list(CRITICAL_GATES),
                  'broker_order_calls':0, 'real_orders_sent':0, 'live_approval_granted':False,
                  'execution':'BLOCKED'}
        print('STEP90: SEQUENTIAL APPROVAL REHEARSAL — LIVE EXECUTION BLOCKED')
        print('NY:', now.isoformat(), '| ticket expires:', ticket['expires_ny'])
        print('Unresolved:', ', '.join(unresolved) if unresolved else 'none listed (independent checks still required)')
        for i, o in enumerate(report['orders'], 1):
            print(f"{i}/3 {o['symbol']} BUY {o['qty']} @ ${o['reference_limit_usd']} — REFERENCE ONLY")
        print('Total estimated:', ticket['total_estimate_usd'], 'USD (0.25% user-attested fee only)')
        if args.review:
            print('\nREHEARSAL ONLY. Typing acknowledgement DOES NOT authorize or place broker orders.')
            for i, o in enumerate(report['orders'], 1):
                if datetime.now(ZoneInfo('America/New_York')) >= datetime.fromisoformat(ticket['expires_ny']):
                    print('Ticket expired; remaining reviews skipped.')
                    break
                expected = f"REVIEW {o['symbol']} {o['qty']}"
                try:
                    entered = input(f"[{i}/3] Type '{expected}' to acknowledge review, or Enter to stop: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print('\nReview stopped.')
                    break
                if entered != expected:
                    print('Review stopped (no orders).')
                    break
                o['review_acknowledged'] = True
                print('Review acknowledged ONLY; no trade authorized or transmitted.')
        BASE.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print('Report:', REPORT)
        print('NO LIVE ORDER APPROVAL. NO BROKER BUY/SELL COMMANDS. NO ORDERS SENT.')
        return 0
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError) as e:
        print('BLOCKED: invalid or expired order ticket:', str(e))
        return 3

if __name__ == '__main__':
    sys.exit(main())
