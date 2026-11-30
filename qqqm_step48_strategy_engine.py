#!/usr/bin/env python3
"""QQQM live-strategy planner, no brokerage order transport.

Reads the existing STEP46 SQLite ledger, never changes it. A JSON market snapshot
is only an INPUT to a proposed plan, not proof of live prices or trading eligibility.
All order actions are hard blocked. No paper fills or backtesting.
"""
import argparse
import json
import sqlite3
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

DB = Path('qqqm_state/cycle_ledger.sqlite3')

def dec(x):
    d = Decimal(str(x))
    if not d.is_finite() or d <= 0:
        raise ValueError('Price/EMA must be positive and finite')
    return d

def quantity(shares, fraction):
    return min(shares, max(1, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR))))

def load_state():
    if not DB.is_file():
        raise ValueError('STEP46 ledger missing')
    with sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True) as con:
        m = dict(con.execute('SELECT key,value FROM meta'))
        today_buys = con.execute('SELECT COUNT(*) FROM fills WHERE bucket IN (\'A\',\'B\') AND day = date(\'now\')').fetchone()[0]
    for key in ('symbol','profile','shares','total_cost','cycle_day','cycle_number','pending_reconciliation','pending_rollover','execution'):
        if key not in m:
            raise ValueError('Missing ledger field: '+key)
    if m['symbol'] != 'QQQM' or m['profile'] != 'quant_bin' or m['execution'] != 'BLOCKED':
        raise ValueError('Unexpected account/ledger settings')
    shares = int(m['shares'])
    if shares < 0:
        raise ValueError('Invalid share count')
    total = Decimal(m['total_cost'])
    if total < 0 or (shares and total <= 0):
        raise ValueError('Invalid cost basis')
    return m, shares, total / shares if shares else None

def plan(m, shares, avg, market):
    if not isinstance(market, dict):
        raise ValueError('Snapshot must be a JSON object')
    if market.get('symbol') != 'QQQM':
        raise ValueError('Only QQQM supported')
    price = dec(market['price'])
    prior_close = dec(market['prior_completed_close'])
    e20 = dec(market['prior_completed_ema20'])
    e60 = dec(market['prior_completed_ema60'])
    day = int(m['cycle_day'])
    if day < 0 or day > 40:
        raise ValueError('Cycle day out of range')
    # This tool NEVER accepts a simulated cash balance as permission to order.
    buying_power = market.get('assumed_buying_power_usd')
    if buying_power is not None:
        buying_power = Decimal(str(buying_power))
        if not buying_power.is_finite() or buying_power < 0:
            raise ValueError('Invalid hypothetical funds')
    out = {'symbol':'QQQM','cycle_number':int(m['cycle_number']), 'cycle_day':day,
           'strategy_shares':shares,'avg_cost_usd':str(avg) if avg is not None else None,
           'hypothetical_funds_usd':str(buying_power) if buying_power is not None else None,
           'orders_enabled':False,'broker_orders_sent':0,'proposals':[],
           'blockers':['NO_ORDER_TRANSPORT','BROKER_RECONCILIATION_NOT_VERIFIED',
                       'OPEN_ORDERS_NOT_VERIFIED','MARKET_SESSION_AND_QUOTES_NOT_VERIFIED']}
    if m['pending_reconciliation'] != 'NO':
        out['blockers'].append('LEDGER_PENDING_RECONCILIATION')
    if m['pending_rollover'] != 'NO':
        out['blockers'].append('ROLLOVER_PENDING')
    if day == 0:
        out['blockers'].append('CYCLE_NOT_STARTED')
        return out
    if shares and avg is not None and price >= avg * Decimal('1.25'):
        bullish = prior_close > e60 and e20 > e60
        fraction = Decimal('0.25') if bullish else Decimal('0.50')
        out['proposals'].append({'side':'SELL','shares':quantity(shares,fraction),
                                 'reason':'TAKE_PROFIT_25_PERCENT',
                                 'sell_fraction':str(fraction), 'cycle_rollover_after_confirmed_fill':True})
        return out
    if shares and day == 40:
        out['proposals'].append({'side':'SELL','shares':quantity(shares,Decimal('0.25')),
                                 'reason':'DAY40_NO_TAKE_PROFIT',
                                 'cycle_rollover_after_confirmed_fill':True})
        return out
    # Both buy candidates are evaluated independently, not if/elif.
    # A is valid only at verified market close; B is a limit price at/below cost.
    out['proposals'].append({'side':'BUY','bucket':'A','shares':1,
                             'reason':'DAILY_CLOSE_ONLY', 'requires_verified_close':True})
    if shares and avg is not None:
        out['proposals'].append({'side':'BUY','bucket':'B','shares':1,
                                 'limit_price_max_usd':str(avg),
                                 'reason':'LIMIT_AT_OR_BELOW_AVERAGE_COST',
                                 'requires_price_at_or_below_average':True})
    if buying_power is not None:
        out['funding_note'] = ('Hypothetical only; live broker USD orderable must be independently checked. '
                               'Do not treat this assumption as buying power.')
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['status','plan'])
    ap.add_argument('--snapshot', type=Path, help='JSON snapshot; planning input only')
    args = ap.parse_args()
    m, shares, avg = load_state()
    if args.action == 'status':
        print(f'QQQM ENGINE | cycle={m["cycle_number"]} day={m["cycle_day"]} shares={shares} avg={avg}')
        print('RECONCILIATION:',m['pending_reconciliation'],'| EXECUTION BLOCKED | ZERO ORDERS SENT')
        return
    if args.snapshot is None:
        ap.error('--snapshot required for plan')
    data = json.loads(args.snapshot.read_text(encoding='utf-8'))
    print(json.dumps(plan(m, shares, avg, data), ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
