#!/usr/bin/env python3
"""Kiwoom VOL_CAP45 first-entry executor. Fail closed; live requires --live and typed approval.
No credentials stored. Run from ~/stock_quant with CSVs in data/.
"""
import argparse
import datetime as dt
import itertools
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

SYMS = ('TSLA', 'NVDA', 'QQQ')
PROFILE = 'quant_bin'
BUDGET = 3000.0
FEE = .0025
MAX_WEIGHT = .45
STATE = Path('live_state/volcap45_first_entry.json')
CLI = str(Path.home() / '.local/bin/kiwoomcli')


def call(args, *, allow_no_orders=False):
    r = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=35)
    combined = (r.stdout + '\n' + r.stderr).strip()
    if allow_no_orders and r.returncode != 0 and '571758' in combined and '미체결내역이 없습니다' in combined:
        return {'result_list': []}
    if r.returncode != 0:
        raise RuntimeError('CLI query failed: ' + combined[:400])
    try:
        result = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError('Non-JSON broker response: ' + combined[:300])
    if result.get('return_code', 0) != 0:
        raise RuntimeError('Broker error: ' + str(result.get('return_msg', 'unknown')))
    return result


def acct(which, *opts):
    return call(['overseas', 'accounts', which, *opts, '--profile', PROFILE, '--format', 'json'], allow_no_orders=which == 'open-orders')


def signal_date():
    now = dt.datetime.now(ZoneInfo('America/New_York'))
    frames = []
    for s in SYMS:
        d = pd.read_csv('data/' + s + '.csv')
        if not {'Date', 'Close'}.issubset(d.columns):
            raise RuntimeError('CSV columns missing: ' + s)
        dates = pd.to_datetime(d['Date'], errors='raise').dt.date
        vals = pd.to_numeric(d['Close'], errors='raise')
        series = pd.Series(vals.to_numpy(), index=dates, name=s)
        if series.index.has_duplicates or series.isna().any() or (series <= 0).any():
            raise RuntimeError('Bad CSV: ' + s)
        frames.append(series)
    df = pd.concat(frames, axis=1, join='inner').sort_index()
    df = df.loc[df.index < now.date()].dropna()
    if len(df) < 62 or (now.date() - df.index[-1]).days > 4:
        raise RuntimeError('Missing or stale completed close')
    # Initial entry matches step16_hybrid.simulate: equal weights, not volatility weights.
    return str(df.index[-1]), {s: float(df[s].iloc[-1]) for s in SYMS}


def quote(sym, now):
    d = call(['overseas', 'orderbooks', 'list', '--exchange', 'NASDAQ', '--code', sym, '--profile', PROFILE, '--format', 'json'])
    if d.get('stk_cd') != sym or str(d.get('dt', '')) != now.strftime('%Y%m%d'):
        raise RuntimeError('Stale quote date for ' + sym)
    # Broker's leading +/- is direction indicator, not a negative share price.
    raw = str(d.get('sel_1bid', ''))
    px = abs(float(raw))
    if not math.isfinite(px) or px <= 0:
        raise RuntimeError('Bad ask for ' + sym)
    hm = str(d.get('bid_tm', ''))
    if not re.fullmatch(r'\d{1,2}:\d{2}', hm):
        raise RuntimeError('Missing quote timestamp for ' + sym)
    hour, minute = map(int, hm.split(':'))
    stamped = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    age = (now - stamped).total_seconds()
    if age < -30 or age > 90:
        raise RuntimeError(f'Stale quote for {sym}: {hm}, age={age:.0f}s')
    return round(px, 4)


def choose(prices, budget):
    # Integer share optimizer. Maximize deployed capital subject to invested-asset
    # cap and keep initial allocation close to 1/3 each. Non-zero all three.
    choices = []
    ranges = [range(1, min(30, int(budget / prices[s]) + 1)) for s in SYMS]
    for q in itertools.product(*ranges):
        values = [q[i] * prices[s] for i, s in enumerate(SYMS)]
        gross = sum(values)
        if gross * (1 + FEE) > budget or max(values) / gross > MAX_WEIGHT:
            continue
        drift = sum((v / gross - 1 / 3) ** 2 for v in values)
        choices.append((gross, -drift, q))
    if not choices:
        raise RuntimeError('No feasible integer allocation')
    # Prioritize initial equal-weight closeness, then deployed capital.
    _, _, q = max(choices, key=lambda x: (x[1], x[0]))
    return dict(zip(SYMS, q))


def persist(state):
    STATE.parent.mkdir(exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, STATE)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--live', action='store_true', help='Submit real orders after typed approval')
    a = p.parse_args()
    if not Path(CLI).exists():
        raise RuntimeError('kiwoomcli missing')
    if STATE.exists():
        raise RuntimeError('Existing live execution state. Reconcile manually before any rerun: ' + str(STATE))
    ny = dt.datetime.now(ZoneInfo('America/New_York'))
    if ny.weekday() >= 5 or not (dt.time(9, 35) <= ny.time() <= dt.time(15, 50)):
        raise RuntimeError('Not within conservative NY regular-session window')
    date, closes = signal_date()
    balance = acct('balance', '--pages', '0')
    cash = acct('cash')
    pending = acct('open-orders', '--pages', '0')
    if pending.get('result_list'):
        raise RuntimeError('Open orders exist: no new order')
    positions = {r['stk_cd']: int(r['qty']) for r in balance.get('result_list', [])}
    if any(positions.get(s, 0) != 0 for s in SYMS):
        raise RuntimeError('Already holding strategy stocks; first-entry order blocked')
    usd = [r for r in cash.get('result_list', []) if r.get('crnc_code') == 'USD']
    if len(usd) != 1:
        raise RuntimeError('Ambiguous USD cash')
    available = float(usd[0]['fc_ord_alowa'])
    budget = min(BUDGET, available)
    prices = {s: quote(s, dt.datetime.now(ZoneInfo('America/New_York'))) for s in SYMS}
    qty = choose(prices, budget)
    gross = sum(prices[s] * qty[s] for s in SYMS)
    plan = {'signal_date': date, 'mode': 'INITIAL_EQUAL_WEIGHT_THEN_MONTHLY_VOL_CAP45',
            'quotes': prices, 'quantities': qty, 'gross': round(gross, 2),
            'estimated_fee': round(gross * FEE, 2), 'budget': budget,
            'non_target_holdings_untouched': {k:v for k,v in positions.items() if k not in SYMS}}
    print(json.dumps(plan, ensure_ascii=False, indent=2), flush=True)
    if not a.live:
        print('PREVIEW ONLY. To attempt real orders: python quant_live_volcap45.py --live')
        return
    # Never claim that an unverified order schema is safe. Confirm CLI supports expected flags.
    help_result = subprocess.run([CLI, 'overseas', 'orders', 'buy', '--help'], text=True, capture_output=True, timeout=15)
    help_text = help_result.stdout + help_result.stderr
    for flag in ('--exchange', '--code', '--qty', '--price', '--order-type', '--profile', '--format', '--confirm'):
        if help_result.returncode or flag not in help_text:
            raise RuntimeError('Broker CLI order syntax not verified (' + flag + '); STOP, do not improvise')
    approval = input('REAL MONEY: type EXACTLY "BUY TSLA NVDA QQQ" to submit: ').strip()
    if approval != 'BUY TSLA NVDA QQQ':
        raise RuntimeError('Not approved')
    # Persist before the first network write. If the process crashes, block rerun.
    state = {'status': 'SUBMISSION_STARTED_RECONCILE_BEFORE_RETRY', 'plan': plan, 'responses': []}
    persist(state)
    for s in SYMS:
        command = ['overseas', 'orders', 'buy', '--exchange', 'NASDAQ', '--code', s,
                   '--qty', str(qty[s]), '--price', str(prices[s]), '--order-type', 'limit',
                   '--profile', PROFILE, '--format', 'json', '--confirm']
        try:
            result = call(command)
            state['responses'].append({'symbol': s, 'response': result})
            persist(state)
            print(s, 'ORDER RESPONSE:', json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:
            state['responses'].append({'symbol': s, 'status': 'UNKNOWN_CHECK_BROKER', 'error': str(exc)})
            persist(state)
            raise RuntimeError('STOP: uncertain order state. Check broker order history; NEVER blindly rerun') from exc
    state['status'] = 'ALL_ORDER_REQUESTS_RETURNED_CHECK_FILLS'
    persist(state)
    print('All requests returned; verify fills in broker. Not a fill confirmation.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('BLOCKED:', e, file=sys.stderr)
        sys.exit(1)
