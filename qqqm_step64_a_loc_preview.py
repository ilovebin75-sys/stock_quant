#!/usr/bin/env python3
"""STEP64 A-buy QQQM LOC +10% local preview ONLY. No broker calls/orders.

The input is a manually supplied illustrative/reference price, NOT a verified
live quote. This module cannot submit an order and never modifies the ledger.
"""
import argparse
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path
import sqlite3
from qqqm_auto_control import locked, read_state

DB = Path('qqqm_state/cycle_ledger.sqlite3')


def price_arg(raw):
    try:
        p = Decimal(raw)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError('Invalid price') from exc
    if not p.is_finite() or p <= 0 or p > Decimal('1000000'):
        raise argparse.ArgumentTypeError('Price must be finite, positive, and <= 1000000')
    return p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-price', type=price_arg, required=True,
                        help='Manual reference price (USD), NOT a verified live quote')
    args = parser.parse_args()
    limit = (args.reference_price * Decimal('1.10')).quantize(Decimal('0.01'), rounding=ROUND_UP)
    with locked():
        state = read_state()
        try:
            con = sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True)
            try:
                meta = dict(con.execute('SELECT key,value FROM meta'))
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            meta = {}
        print('STEP64 | QQQM A-BUY LOC +10% | LOCAL PREVIEW ONLY')
        print('CONTROL:', state['mode'])
        print('LEDGER EXECUTION:', meta.get('execution', 'UNAVAILABLE'))
        print('REFERENCE PRICE (MANUAL, NOT LIVE): $' + str(args.reference_price))
        print('A-BUY LOC LIMIT (+10%, ROUND UP): $' + format(limit, '.2f'))
        print('QUANTITY: 1 QQQM | EXCHANGE: NASDAQ | PROFILE: quant_bin')
        print('EXAMPLE CLI (NOT EXECUTED):')
        print('kiwoomcli overseas orders buy --exchange NASDAQ --code QQQM '
              f'--qty 1 --order-type loc --price {limit:.2f} --profile quant_bin --format json')
        print('ORDER: BLOCKED | NO --confirm | NO BROKER CALLS | NO LEDGER WRITES')
        print('NOT VALIDATED: live quote freshness, funds, session, LOC cutoff, open orders, fills')
        print('NOTE: LOC execution is NOT guaranteed; actual execution depends on broker/exchange rules.')


if __name__ == '__main__':
    main()
