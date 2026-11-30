#!/usr/bin/env python3
"""STEP54: refresh Kiwoom QQQM completed closes and review strategy; NEVER order."""
import argparse
import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import qqqm_step48_strategy_engine as engine

NY = ZoneInfo('America/New_York')

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--as-of', help='New York strategy date YYYY-MM-DD; default today in NY')
    p.add_argument('--pages', type=int, default=8)
    p.add_argument('--profile', default='quant_bin', choices=['quant_bin'])
    p.add_argument('--confirm-real-read', action='store_true')
    a = p.parse_args()
    if not a.confirm_real_read:
        p.error('--confirm-real-read required; no orders are ever sent')
    as_of = date.fromisoformat(a.as_of) if a.as_of else datetime.now(NY).date()
    if as_of > datetime.now(NY).date():
        p.error('future NY date not permitted')
    if not 1 <= a.pages <= 20:
        p.error('--pages must be 1..20')
    if not Path('qqqm_step53_kiwoom_ema.py').is_file():
        sys.exit('BLOCKED: STEP53 script missing in ~/stock_quant')
    if not Path('qqqm_step48_strategy_engine.py').is_file():
        sys.exit('BLOCKED: STEP48 script missing in ~/stock_quant')
    cmd = [sys.executable, 'qqqm_step53_kiwoom_ema.py', '--profile', a.profile,
           '--pages', str(a.pages), '--as-of', as_of.isoformat(), '--confirm-real-read']
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=100, check=False)
    if result.returncode:
        sys.exit('BLOCKED: STEP53 data refresh failed:\n' + (result.stderr or result.stdout)[-1200:])
    evidence_path = Path('qqqm_state/market_evidence') / f'qqqm_ema_before_{as_of.isoformat()}.json'
    evidence = json.loads(evidence_path.read_text(encoding='utf-8'))
    required = ['symbol','as_of_ny','latest_completed_session','completed_sessions',
                'latest_completed_close','ema20','ema60','source','execution_approved']
    if any(k not in evidence for k in required):
        sys.exit('BLOCKED: EMA evidence fields missing')
    if (evidence['symbol'] != 'QQQM' or evidence['as_of_ny'] != as_of.isoformat()
            or evidence['execution_approved'] is not False or evidence['completed_sessions'] < 120
            or evidence['source'] != 'kiwoomcli overseas quotes daily-price; API usa20590'):
        sys.exit('BLOCKED: invalid EMA evidence provenance')
    last = date.fromisoformat(evidence['latest_completed_session'])
    if not last < as_of or (as_of-last).days > 5:
        sys.exit('BLOCKED: latest completed session date invalid/stale')
    m, shares, avg = engine.load_state()
    snapshot = {
        'symbol': 'QQQM',
        # Last completed close is a REVIEW proxy, NOT a live quote or executable price.
        'price': evidence['latest_completed_close'],
        'prior_completed_close': evidence['latest_completed_close'],
        'prior_completed_ema20': evidence['ema20'],
        'prior_completed_ema60': evidence['ema60'],
    }
    proposal = engine.plan(m, shares, avg, snapshot)
    proposal['blockers'].append('LAST_COMPLETED_CLOSE_NOT_LIVE_EXECUTABLE_QUOTE')
    proposal['blockers'].append('EMA_EVIDENCE_ONLY_NOT_MARKET_SESSION_AUTHORIZATION')
    out = {
        'step': 54, 'mode': 'READ_ONLY_STRATEGY_REVIEW', 'execution_enabled': False,
        'broker_orders_sent': 0, 'strategy_date_ny': as_of.isoformat(),
        'market_data': evidence, 'market_price_kind': 'PREVIOUS_COMPLETED_CLOSE_NOT_LIVE',
        'strategy_review': proposal,
        'warning': 'Cycle day=0 cannot produce actionable buy/sell plan; live order transport remains unimplemented.'
    }
    print('STEP54 | KIWOOM QQQM -> EMA -> STRATEGY REVIEW | NO ORDERS')
    print(f'PRIOR SESSION: {last} | CLOSE: ${evidence["latest_completed_close"]:.4f}')
    print(f'EMA20: {evidence["ema20"]:.4f} | EMA60: {evidence["ema60"]:.4f} | BULLISH: {evidence["bullish_for_tp_fraction"]}')
    print(f'CYCLE: {m["cycle_number"]} | DAY: {m["cycle_day"]} | SHARES: {shares} | AVG: {avg}')
    print('PROPOSALS:', json.dumps(proposal['proposals'], ensure_ascii=False))
    print('BLOCKERS:', ', '.join(proposal['blockers']))
    print('ZERO BROKER ORDERS | NO LEDGER WRITES')
    dest = Path('qqqm_state/market_evidence') / f'qqqm_step54_review_{as_of.isoformat()}.json'
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print('REVIEW:', dest)

if __name__ == '__main__':
    main()
