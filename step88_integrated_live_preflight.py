#!/usr/bin/env python3
"""STEP 88: integrated READ-ONLY live account/quote/order preview.
NO buy/sell API calls. NO --confirm broker order calls. NO live approval capability.
"""
import argparse
import json
import re
import sqlite3
import subprocess
from datetime import datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
TARGET = {'TSLA': Decimal('.257'), 'NVDA': Decimal('.293'), 'QQQ': Decimal('.450')}
BUDGET = Decimal('3000')
FEE_PCT = Decimal('.25')  # USER-ATTESTED, NOT independently verified
OUT = Path('step23_kiwoom_results/step88_integrated_preflight_redacted.json')
DB = Path('step23_kiwoom_results/approval_orders.sqlite3')
EMPTY_ERRORS = {'open_orders': '해당 계좌의미체결내역이 없습니다', 'fills': '해당 계좌의 체결내역이 없습니다'}


def dec(v):
    try:
        x = Decimal(str(v).replace(',', '').strip())
        if not x.is_finite():
            raise ValueError('not finite')
        return x
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('INVALID_NUMERIC_FIELD')


def cli(args, profile, empty_kind=None):
    cmd = ['kiwoomcli', *args, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('BROKER_READ_UNAVAILABLE')
    raw = (p.stdout or '') + '\n' + (p.stderr or '')
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        data = None
    if p.returncode != 0 or not isinstance(data, dict) or str(data.get('return_code')) != '0':
        if empty_kind in EMPTY_ERRORS and '[2000]' in raw and EMPTY_ERRORS[empty_kind] in raw:
            return {'_empty_reported': True}
        raise RuntimeError('BROKER_READ_FAILED')
    return data


def rows_of(d):
    rows = d.get('result_list')
    if not isinstance(rows, list):
        raise ValueError('UNEXPECTED_RESULT_LIST')
    return rows


def parse_holdings(d):
    holdings = {}
    for row in rows_of(d):
        if not isinstance(row, dict):
            raise ValueError('INVALID_HOLDINGS_ROW')
        sym = str(row.get('stk_cd', '')).strip().upper()
        q = dec(row.get('qty'))
        if not sym or q < 0 or q != q.to_integral_value():
            raise ValueError('INVALID_HOLDINGS_QTY_OR_SYMBOL')
        holdings[sym] = holdings.get(sym, 0) + int(q)
    return holdings


def local_guard(db):
    if not db.is_file():
        raise ValueError('LOCAL_GUARD_DB_MISSING')
    conn = sqlite3.connect(f'file:{db.resolve()}?mode=ro', uri=True, timeout=10)
    try:
        rows = conn.execute('SELECT state, COUNT(*) FROM step77_intents GROUP BY state').fetchall()
        return {'count': sum(n for _, n in rows), 'states': {str(s): n for s, n in rows}}
    finally:
        conn.close()


def optimizer(asks):
    # Integer-share optimizer: primary objective = allocation-weight squared error;
    # secondary objective = spend more, WITHOUT violating hard 45% weight cap.
    # This is a fresh *candidate*, not proof of strategy parity with historical engine.
    best = None
    fee_mult = Decimal('1') + FEE_PCT / Decimal('100')
    maxq = {s: min(100, int(BUDGET / (asks[s] * fee_mult))) for s in SYMBOLS}
    for a in range(maxq['TSLA'] + 1):
        for b in range(maxq['NVDA'] + 1):
            for c in range(maxq['QQQ'] + 1):
                qs = {'TSLA': a, 'NVDA': b, 'QQQ': c}
                costs = {s: asks[s] * qs[s] for s in SYMBOLS}
                gross = sum(costs.values(), Decimal('0'))
                if gross <= 0 or gross * fee_mult > BUDGET:
                    continue
                weights = {s: costs[s] / gross for s in SYMBOLS}
                if any(w > Decimal('.45') for w in weights.values()):
                    continue
                err = sum((weights[s] - TARGET[s]) ** 2 for s in SYMBOLS)
                key = (err, -gross, a, b, c)
                if best is None or key < best[0]:
                    best = (key, qs, costs, weights, gross)
    if best is None:
        return None
    _, qs, costs, weights, gross = best
    fee = (gross * FEE_PCT / 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    return {'qty': qs, 'gross_usd': str(gross.quantize(Decimal('.01'))),
            'estimated_fee_usd': str(fee), 'estimated_total_usd': str((gross + fee).quantize(Decimal('.01'))),
            'remaining_budget_usd': str((BUDGET - gross - fee).quantize(Decimal('.01'))),
            'actual_weights_pct': {s: str((weights[s] * 100).quantize(Decimal('.01'))) for s in SYMBOLS},
            'per_symbol_gross_usd': {s: str(costs[s].quantize(Decimal('.01'))) for s in SYMBOLS},
            'optimization_note': 'weight-error first, higher spend second; 45% hard cap; independently validate against strategy engine'}


def main():
    p = argparse.ArgumentParser(description='STEP88 READ-ONLY integration: NEVER sends orders')
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    args = p.parse_args()
    if not args.confirm_real_read:
        p.error('--confirm-real-read permits account reads ONLY; NOT trade approval')
    now = datetime.now(ZoneInfo('America/New_York'))
    gates = {}
    report = {'step': 88, 'mode': 'READ_ONLY_NO_ORDER_CODE', 'ny_checked': now.isoformat(),
              'strategy_budget_usd': str(BUDGET), 'fee_percent_user_attested': str(FEE_PCT),
              'quotes': {}, 'candidate': None, 'gates': gates, 'orders_sent': 0,
              'approval_granted': False, 'overall': 'BLOCKED'}
    gates['weekday_regular_session_window'] = now.weekday() < 5 and time(9, 35) <= now.time() < time(16, 0)
    # NY market holiday / early-close calendar is NOT independently validated.
    gates['market_calendar_verified'] = False
    try:
        h = parse_holdings(cli(['overseas', 'accounts', 'balance', '--pages', '0'], args.profile))
        report['holdings'] = {'targets': {s: h.get(s, 0) for s in SYMBOLS},
                              'other_symbols': sorted(s for s in h if s not in SYMBOLS)}
        gates['holdings_valid'] = True
        gates['targets_flat'] = all(h.get(s, 0) == 0 for s in SYMBOLS)
    except (ValueError, RuntimeError) as e:
        report['holdings_error'] = str(e)
        gates['holdings_valid'] = False
        gates['targets_flat'] = False
    try:
        d = cli(['overseas', 'accounts', 'cash'], args.profile)
        usd = [r for r in rows_of(d) if isinstance(r, dict) and str(r.get('crnc_code')) == 'USD']
        if len(usd) != 1:
            raise ValueError('USD_CASH_ROW_NOT_UNIQUE')
        cash = dec(usd[0].get('fc_ord_alowa'))
        report['usd_orderable'] = str(cash)
        gates['cash_at_least_budget'] = cash >= BUDGET
    except (ValueError, RuntimeError) as e:
        report['cash_error'] = str(e)
        gates['cash_at_least_budget'] = False
    for label, subcmd, kind in (
        ('open_orders', ['overseas', 'accounts', 'open-orders', '--pages', '0'], 'open_orders'),
        ('fills_today', ['overseas', 'accounts', 'order-fills-daily', '--date', now.strftime('%Y%m%d'),
                         '--order', 'order-desc', '--side', 'all', '--pages', '0'], 'fills')):
        try:
            d = cli(subcmd, args.profile, empty_kind=kind)
            count = 0 if d.get('_empty_reported') else len(rows_of(d))
            report[label] = {'count': count, 'empty_reported': bool(d.get('_empty_reported'))}
            gates[label + '_clear'] = count == 0
        except (ValueError, RuntimeError) as e:
            report[label] = {'error': str(e)}
            gates[label + '_clear'] = False
    try:
        g = local_guard(DB)
        report['local_guard'] = g
        gates['local_guard_empty'] = g['count'] == 0
    except (ValueError, sqlite3.Error, OSError) as e:
        report['local_guard'] = {'error': type(e).__name__}
        gates['local_guard_empty'] = False
    asks = {}
    for s in SYMBOLS:
        try:
            d = cli(['overseas', 'orderbooks', 'list', '--exchange', 'NASDAQ', '--code', s], args.profile)
            if str(d.get('stk_cd', '')).strip().upper() != s or d.get('stex_tp') != 'ND':
                raise ValueError('QUOTE_SYMBOL_OR_EXCHANGE_MISMATCH')
            ask = dec(d.get('sel_1bid'))
            bid = dec(d.get('buy_1bid'))
            if ask <= 0 or bid <= 0 or bid > ask:
                raise ValueError('INVALID_BID_ASK')
            ts = datetime.strptime(str(d['dt']) + str(d['bid_tm']), '%Y%m%d%H:%M').replace(tzinfo=ZoneInfo('America/New_York'))
            age = (datetime.now(ZoneInfo('America/New_York')) - ts).total_seconds()
            # Minute-only quote timestamps can appear a few seconds ahead due to clock/feed offsets;
            # require 0..90 seconds, no automatic acceptance of future timestamps.
            fresh = 0 <= age <= 90
            report['quotes'][s] = {'ask': str(ask), 'bid': str(bid), 'age_seconds': round(age, 1), 'fresh': fresh}
            if fresh:
                asks[s] = ask
        except (ValueError, KeyError, RuntimeError) as e:
            report['quotes'][s] = {'error': str(e)}
    gates['all_quotes_fresh'] = len(asks) == len(SYMBOLS)
    if gates['all_quotes_fresh']:
        report['candidate'] = optimizer(asks)
    gates['candidate_exists'] = report['candidate'] is not None
    # Unverified requirements are explicitly fail-closed; no live order command exists in this file.
    for k in ('actual_fee_independently_verified', 'historical_reconciliation_verified',
              'broker_order_schema_verified', 'broker_linked_idempotency_verified',
              'live_order_approval', 'order_execution_enabled'):
        gates[k] = False
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP88: INTEGRATED READ-ONLY PREFLIGHT — BLOCKED')
    print('NY:', report['ny_checked'])
    print('Holdings:', report.get('holdings', report.get('holdings_error')))
    print('USD orderable:', report.get('usd_orderable', report.get('cash_error')))
    for s in SYMBOLS:
        print(s, 'quote:', report['quotes'].get(s))
    print('Candidate (NOT approved):', json.dumps(report['candidate'], ensure_ascii=False))
    print('BLOCKED GATES:', ', '.join(k for k, v in gates.items() if not v))
    print('Status:', OUT)
    print('NO ORDERS SENT. NO LIVE ORDER APPROVAL GRANTED.')


if __name__ == '__main__':
    main()
