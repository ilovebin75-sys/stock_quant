#!/usr/bin/env python3
"""Read-only QQQM daily-close collection and EMA evidence. No orders or ledger writes."""
import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')

def price(v):
    if v is None:
        raise ValueError('missing close')
    n = abs(float(str(v).replace(',', '').strip()))  # Kiwoom signs encode direction
    if not math.isfinite(n) or n <= 0:
        raise ValueError('invalid close')
    return n

def ema(values, span):
    # Seed with SMA(span), then standard recursive EMA
    alpha = 2 / (span + 1)
    result = sum(values[:span]) / span
    for v in values[span:]:
        result = alpha * v + (1 - alpha) * result
    return result

def main():
    ap = argparse.ArgumentParser(description='QQQM Kiwoom daily closes -> EMA20/60. Read only; NO orders.')
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--pages', type=int, default=4)
    ap.add_argument('--as-of', required=True, help='US-local strategy date YYYY-MM-DD; only completed sessions strictly before this date')
    ap.add_argument('--output-dir', default='qqqm_state/market_evidence')
    ap.add_argument('--confirm-real-read', action='store_true')
    a = ap.parse_args()
    if not a.confirm_real_read:
        ap.error('--confirm-real-read required')
    if not 1 <= a.pages <= 20:
        ap.error('--pages must be 1..20')
    try:
        as_of = date.fromisoformat(a.as_of)
    except ValueError:
        ap.error('invalid --as-of date')
    now_ny = datetime.now(NY)
    if as_of > now_ny.date():
        ap.error('--as-of cannot be in the future in New York')
    exe = shutil.which('kiwoomcli')
    if not exe:
        sys.exit('BLOCKED: kiwoomcli not found in PATH')
    cmd = [exe, 'overseas', 'quotes', 'daily-price', '--exchange', 'NASDAQ', '--code', 'QQQM', '--pages', str(a.pages), '--profile', a.profile, '--format', 'json']
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=65, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(f'BLOCKED: read-only quote request failed: {type(exc).__name__}')
    if run.returncode != 0:
        sys.exit(f'BLOCKED: kiwoomcli read failed (exit={run.returncode}); no raw response displayed')
    try:
        payload = json.loads(run.stdout)
        if not isinstance(payload, dict) or str(payload.get('return_code')) != '0' or not isinstance(payload.get('result_list'), list):
            raise ValueError('unexpected API response')
        rows = payload['result_list']
    except (ValueError, TypeError, KeyError):
        sys.exit('BLOCKED: invalid JSON/API response')
    closes = {}
    try:
        for r in rows:
            if not isinstance(r, dict):
                raise ValueError('non-object row')
            day = datetime.strptime(str(r['dt']), '%Y%m%d').date()
            if day >= as_of:  # previous completed sessions only; no lookahead
                continue
            p = price(r['cur_prc'])
            if day in closes and abs(closes[day] - p) > 1e-8:
                raise ValueError('conflicting duplicate daily close')
            closes[day] = p
    except (ValueError, TypeError, KeyError) as exc:
        sys.exit(f'BLOCKED: bad price data ({exc})')
    ordered = sorted(closes.items())
    if len(ordered) < 120:
        sys.exit(f'BLOCKED: {len(ordered)} completed daily closes; need >=120 for EMA60 warmup. Increase --pages. No files written.')
    # Guard against stale prices. A holiday/weekend can produce several calendar days gap.
    last_day = ordered[-1][0]
    if (as_of - last_day).days > 5:
        sys.exit(f'BLOCKED: latest daily close {last_day} is stale relative to {as_of}')
    vals = [p for _, p in ordered]
    e20, e60 = ema(vals, 20), ema(vals, 60)
    last_close = vals[-1]
    trend = last_close > e60 and e20 > e60
    output = Path(a.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    csvpath = output / f'qqqm_completed_closes_before_{as_of.isoformat()}.csv'
    jsonpath = output / f'qqqm_ema_before_{as_of.isoformat()}.json'
    with csvpath.open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['date', 'close'])
        for d, p in ordered:
            writer.writerow([d.isoformat(), f'{p:.4f}'])
    evidence = {
        'symbol': 'QQQM', 'as_of_ny': as_of.isoformat(), 'latest_completed_session': last_day.isoformat(),
        'completed_sessions': len(ordered), 'latest_completed_close': round(last_close, 4),
        'ema20': round(e20, 6), 'ema60': round(e60, 6), 'bullish_for_tp_fraction': trend,
        'ema_method': 'SMA seed then recursive EMA; warmup >=120 observations',
        'price_sign_handling': 'abs(cur_prc): Kiwoom daily-price sign encodes price change direction',
        'source': 'kiwoomcli overseas quotes daily-price; API usa20590',
        'data_status': 'READ_ONLY_EVIDENCE_NOT_ORDER_AUTHORIZATION', 'execution_approved': False,
    }
    temp = jsonpath.with_suffix('.json.tmp')
    temp.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, jsonpath)
    print('STEP53 QQQM MARKET DATA | READ ONLY | EXECUTION BLOCKED')
    print(f'COMPLETED SESSIONS: {len(ordered)} | LAST: {last_day} | CLOSE: ${last_close:.4f}')
    print(f'EMA20: {e20:.4f} | EMA60: {e60:.4f} | BULLISH: {trend}')
    print(f'CSV: {csvpath}')
    print(f'EMA EVIDENCE: {jsonpath}')
    print('ZERO BROKER ORDERS | NO TRADING LEDGER MODIFICATIONS')

if __name__ == '__main__':
    main()
