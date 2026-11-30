#!/usr/bin/env python3
"""STEP95: read-only VOL_CAP45 completed-day first-entry signal. Never places orders."""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from step16_hybrid import capped_allocation

SYMS = ('TSLA', 'NVDA', 'QQQ')
BUDGET = 3000.0
FEE = 0.0025  # conservative user-stated assumption; broker verification required
DATA = Path('data')
OUT = Path('step23_kiwoom_results/step95_vol_cap45_completed_close_readonly.json')


def broker(args):
    exe = Path.home() / '.local/bin/kiwoomcli'
    if not exe.exists():
        raise RuntimeError('kiwoomcli not found')
    cmd = [str(exe), 'overseas', 'accounts', *args, '--profile', 'quant_bin', '--format', 'json']
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
    if r.returncode != 0:
        raise RuntimeError(f'Broker read-only query failed: {r.stderr.strip()[:350]}')
    data = json.loads(r.stdout)
    if data.get('return_code') != 0:
        raise RuntimeError('Broker query returned nonzero return_code')
    return data


def main():
    now = datetime.now(ZoneInfo('America/New_York'))
    frames = []
    for s in SYMS:
        d = pd.read_csv(DATA / f'{s}.csv')
        if not {'Date', 'Close'}.issubset(d.columns):
            raise RuntimeError(f'{s}: missing Date/Close')
        dt = pd.to_datetime(d['Date'], utc=True, errors='raise').dt.tz_convert(None).dt.normalize()
        v = pd.to_numeric(d['Close'], errors='raise')
        ser = pd.Series(v.to_numpy(dtype=float), index=dt, name=s).sort_index()
        if ser.index.has_duplicates or not np.isfinite(ser.to_numpy()).all() or (ser <= 0).any():
            raise RuntimeError(f'{s}: invalid or duplicate prices')
        frames.append(ser)
    df = pd.concat(frames, axis=1, join='inner').dropna()
    # Exclude all New York same-day observations: intraday daily bars are unfinished.
    excluded_dates = [str(x.date()) for x in df.index[df.index.date >= now.date()]]
    df = df.loc[df.index.date < now.date()]
    if len(df) < 62:
        raise RuntimeError('At least 62 completed common trading days required')
    date = df.index[-1].date()
    if date > now.date():
        raise RuntimeError('Future-dated CSV')
    age = (now.date() - date).days
    if age > 4:
        raise RuntimeError(f'STALE_DATA: common close {date}, NY today {now.date()}, age {age} days')
    # Same-day and future observations were removed before computing signals.
    if date >= now.date():
        raise RuntimeError('Same-day close not approved for execution; wait until next NY date')
    vol = df.pct_change(fill_method=None).rolling(60).std().iloc[-1].to_numpy(dtype=float)
    if not np.isfinite(vol).all() or (vol <= 0).any():
        raise RuntimeError('Invalid 60-day volatility')
    inv = 1.0 / vol
    weights = capped_allocation(inv / inv.sum(), cap=0.45)

    balance = broker(['balance', '--pages', '0'])
    cash_data = broker(['cash'])
    positions = {}
    for row in balance.get('result_list', []):
        code = row.get('stk_cd')
        if code in positions:
            raise RuntimeError(f'Duplicate broker holding {code}')
        positions[code] = int(row['qty'])
    if not any(row.get('crnc_code') == 'USD' for row in cash_data.get('result_list', [])):
        raise RuntimeError('USD cash row missing')
    cash = min(float(row['fc_ord_alowa']) for row in cash_data['result_list'] if row.get('crnc_code') == 'USD')
    if not np.isfinite(cash) or cash < 0:
        raise RuntimeError('Invalid USD cash')
    actual = {s: positions.get(s, 0) for s in SYMS}
    if any(actual.values()):
        raise RuntimeError('NONZERO_TARGET_HOLDINGS: first-entry-only signal blocked; reconcile existing positions')
    # Cash-only initial allocation estimate; not executable order quantities.
    budget = min(BUDGET, cash)
    indicative = {s: round(float(weights[i] * budget / (float(df[s].iloc[-1]) * (1 + FEE))), 4) for i, s in enumerate(SYMS)}
    result = {
        'status': 'READ_ONLY_NOT_EXECUTABLE',
        'strategy': 'VOL_CAP45',
        'as_of_ny': now.isoformat(),
        'signal_close_date': str(date),
        'excluded_same_day_or_future_dates': excluded_dates,
        'completed_close_provider_verified': False,
        'data_age_calendar_days': age,
        'target_weights_pct': {s: round(float(weights[i] * 100), 4) for i, s in enumerate(SYMS)},
        'historical_close_usd': {s: float(df[s].iloc[-1]) for s in SYMS},
        'broker_target_holdings': actual,
        'broker_non_target_holdings': {s: q for s, q in positions.items() if s not in SYMS},
        'available_cash_usd': cash,
        'strategy_budget_usd': budget,
        'fee_assumption': FEE,
        'indicative_fractional_shares_not_orders': indicative,
        'open_orders_verified': False,
        'fresh_execution_quotes_verified': False,
        'monthly_rebalance_history_verified': False,
        'execution_approved': False,
        'orders_sent': False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print('READ ONLY: NO ORDERS SENT')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print(f'STEP94 BLOCKED: {e}', file=sys.stderr)
        sys.exit(1)
