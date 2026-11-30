#!/usr/bin/env python3
"""QQQM-only live strategy controller, stage 1. NO ORDER TRANSPORT.

Reads provisional ledger and optional independently prepared daily close history.
Never places orders. Intended to be extended only after broker reconciliation.
"""
import argparse
import csv
import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

SYMBOL = 'QQQM'

def decimal(v):
    d = Decimal(str(v))
    if not d.is_finite():
        raise ValueError('nonfinite numeric value')
    return d

def ema(values, n):
    if len(values) < n:
        raise ValueError(f'Need at least {n} completed daily closes')
    alpha = Decimal(2) / Decimal(n + 1)
    e = sum(values[:n]) / Decimal(n)
    for v in values[n:]:
        e = alpha * v + (Decimal(1) - alpha) * e
    return e

def load_closes(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    if not rows or not {'date','close'}.issubset(rows[0]):
        raise ValueError('CSV must have date,close columns')
    seen = set()
    out = []
    for r in rows:
        day = dt.date.fromisoformat(r['date'])
        if day in seen:
            raise ValueError('Duplicate daily bar date')
        seen.add(day)
        price = decimal(r['close'])
        if price <= 0:
            raise ValueError('Invalid close')
        out.append((day, price))
    if any(a[0] >= b[0] for a,b in zip(out,out[1:])):
        raise ValueError('Daily bars not strictly chronological')
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['status','evaluate'])
    ap.add_argument('--ledger', default='qqqm_state/initial_ledger.json')
    ap.add_argument('--daily-closes', help='CSV date,close of verified completed QQQM US daily bars')
    ap.add_argument('--reference-price', help='Reference price for theoretical TP evaluation only, not an executable quote')
    args = ap.parse_args()
    state = json.loads(Path(args.ledger).read_text(encoding='utf-8'))
    if state.get('symbol') != SYMBOL or state.get('profile') != 'quant_bin':
        raise SystemExit('BLOCKED: unexpected ledger symbol/profile')
    if state.get('execution_enabled') is not False or state.get('execution_approved') is not False:
        raise SystemExit('BLOCKED: this stage requires explicitly disabled execution')
    qty = state.get('strategy_shares_provisional')
    basis = decimal(state.get('strategy_cost_basis_usd_provisional'))
    if type(qty) is not int or qty < 1 or basis <= 0:
        raise SystemExit('BLOCKED: invalid provisional ledger')
    print('QQQM LIVE CONTROLLER | NO ORDER TRANSPORT')
    print(f'SEED: {qty} share(s) @ ${basis:.4f} | CYCLE: NOT STARTED')
    print('BROKER RECONCILIATION: PENDING | EXECUTION: BLOCKED')
    if args.action == 'status':
        return 0
    if not args.daily_closes:
        print('EVALUATION BLOCKED: --daily-closes missing')
        return 2
    try:
        bars = load_closes(Path(args.daily_closes))
        closes = [p for _,p in bars]
        e20, e60 = ema(closes,20), ema(closes,60)
        trend = closes[-1] > e60 and e20 > e60
        print(f'LAST COMPLETE BAR: {bars[-1][0]} | EMA20: {e20:.4f} | EMA60: {e60:.4f}')
        print('TREND RULE:', '25% profit-sale fraction' if trend else '50% profit-sale fraction')
        if args.reference_price is not None:
            price = decimal(args.reference_price)
            if price <= 0:
                raise ValueError('Invalid reference price')
            threshold = basis * Decimal('1.25')
            print(f'THEORETICAL +25% THRESHOLD: ${threshold:.4f}')
            print('REFERENCE TP CONDITION:', 'MET' if price >= threshold else 'NOT MET')
            if price >= threshold:
                fraction = Decimal('0.25') if trend else Decimal('0.50')
                # Whole shares, minimum 1 if a sale is permitted; never exceed strategy holdings.
                shares = max(1, int(Decimal(qty) * fraction))
                print(f'THEORETICAL SELL SIZE: {min(qty, shares)} share(s)')
    except (OSError, ValueError, InvalidOperation, KeyError) as exc:
        print('EVALUATION BLOCKED:', str(exc))
        return 2
    print('NO BROKER QUOTE / OPEN-ORDER / HOLDINGS CHECK; ZERO ORDERS SENT')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
