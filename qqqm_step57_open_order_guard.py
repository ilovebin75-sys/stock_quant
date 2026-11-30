#!/usr/bin/env python3
"""STEP57: live Kiwoom QQQM open-order guard, read-only broker access.

Classifies endpoint-specific 571758 as NO_OPEN_ORDERS only if the response
unambiguously says no unfilled orders. Saves audit evidence; never submits
orders, changes cycle position, or clears reconciliation flags.
"""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path('qqqm_state/cycle_ledger.sqlite3')
OUT = Path('qqqm_state/market_evidence')
NY = ZoneInfo('America/New_York')
UTC = ZoneInfo('UTC')
NO_OPEN = re.compile(r'571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다')


def classify(returncode, stdout, stderr):
    combined = '\n'.join((stdout, stderr))
    # Error code is interpreted ONLY for the open-orders endpoint, not fills.
    if NO_OPEN.search(combined):
        return 'NO_OPEN_ORDERS_REPORTED', 0, 'API_571758_ENDPOINT_SPECIFIC'
    try:
        data = json.loads(stdout.strip())
    except (ValueError, TypeError):
        return 'UNVERIFIED', None, 'NON_JSON_RESPONSE'
    if not isinstance(data, dict):
        return 'UNVERIFIED', None, 'UNEXPECTED_RESPONSE_TYPE'
    rc = str(data.get('return_code', ''))
    if returncode != 0 or rc not in ('0',):
        return 'UNVERIFIED', None, 'API_ERROR_OR_UNKNOWN_CODE'
    rows = data.get('result_list')
    if not isinstance(rows, list):
        return 'UNVERIFIED', None, 'MISSING_RESULT_LIST'
    # Only treat empty result_list as zero when API explicitly succeeded.
    if not rows:
        return 'NO_OPEN_ORDERS_REPORTED', 0, 'SUCCESS_EMPTY_RESULT_LIST'
    return 'OPEN_ORDERS_PRESENT', len(rows), 'SUCCESS_NONEMPTY_RESULT_LIST'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    p.add_argument('--pages', type=int, default=2)
    p.add_argument('--confirm-real-read', action='store_true')
    a = p.parse_args()
    if not a.confirm_real_read:
        p.error('--confirm-real-read is required')
    if not 1 <= a.pages <= 20:
        p.error('--pages must be 1..20')
    if not DB.is_file():
        sys.exit('BLOCKED: STEP46 ledger missing')
    con = sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True)
    try:
        m = dict(con.execute('SELECT key,value FROM meta'))
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'live_order_intents','broker_fill_events'} <= tables:
            sys.exit('BLOCKED: run STEP49 prepare first')
        unresolved = con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status IN ('SUBMITTING','UNKNOWN','ACCEPTED','PARTIAL')").fetchone()[0]
    finally:
        con.close()
    if any(m.get(k) != v for k,v in {'symbol':'QQQM','profile':'quant_bin','execution':'BLOCKED'}.items()):
        sys.exit('BLOCKED: unexpected ledger identity or execution flag')
    cmd = ['kiwoomcli','overseas','accounts','open-orders','--exchange','NASDAQ',
           '--code','QQQM','--side','all','--pages',str(a.pages),
           '--profile',a.profile,'--format','json']
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=50, check=False)
        status, count, reason = classify(result.returncode, result.stdout, result.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        status, count, reason = 'UNVERIFIED', None, type(exc).__name__
    now = datetime.now(UTC).isoformat()
    today_ny = datetime.now(NY).date().isoformat()
    # Do not persist raw brokerage JSON; it may include account identifiers.
    evidence = {
        'step':57,'source':'kiwoomcli overseas accounts open-orders / ust21050',
        'profile':'quant_bin','symbol':'QQQM','exchange':'NASDAQ',
        'side':'all','pages':a.pages,'checked_utc':now,'checked_ny_date':today_ny,
        'open_order_status':status,'reported_count':count,'classification':reason,
        'local_unresolved_intents':unresolved,
        'ledger_pending_reconciliation':m.get('pending_reconciliation'),
        'ledger_cycle_day':m.get('cycle_day'),
        'execution_approved':False,'orders_sent':0,
        'eligible_for_live_orders':False,
        'note':'No-open-orders response is not position reconciliation or an order authorization.'
    }
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f'qqqm_step57_open_orders_{today_ny}.json'
    dest.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('STEP57 | QQQM OPEN ORDER GUARD | READ ONLY')
    print('BROKER OPEN ORDERS:',status, '| COUNT:',count if count is not None else 'UNKNOWN')
    print('LOCAL UNRESOLVED ORDER INTENTS:',unresolved)
    print('BROKER RECONCILIATION:',m.get('pending_reconciliation'))
    print('CYCLE DAY:',m.get('cycle_day'))
    print('EVIDENCE:',dest)
    print('ZERO ORDERS SENT | NO LEDGER MODIFICATIONS | EXECUTION BLOCKED')
    if status == 'UNVERIFIED':
        sys.exit(2)

if __name__ == '__main__':
    main()
