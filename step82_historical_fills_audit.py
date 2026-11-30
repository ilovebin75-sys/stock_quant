#!/usr/bin/env python3
"""STEP82: Read-only recent historical fills audit. NEVER submits broker orders."""
import argparse
import json
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NO_FILLS = '해당 계좌의 체결내역이 없습니다'
TARGET = {'TSLA', 'NVDA', 'QQQ'}


def query_fills(day, profile):
    cmd = ['kiwoomcli', 'overseas', 'accounts', 'order-fills-daily',
           '--date', day, '--order', 'order-desc', '--side', 'all',
           '--pages', '0', '--profile', profile, '--format', 'json']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=50, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'state': 'ERROR', 'reason': type(exc).__name__}
    combined = (proc.stdout or '') + '\n' + (proc.stderr or '')
    if proc.returncode != 0:
        if NO_FILLS in combined:
            return {'state': 'EMPTY_REPORTED', 'count': 0}
        return {'state': 'ERROR', 'reason': 'CLI_NONZERO'}
    try:
        data = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {'state': 'ERROR', 'reason': 'INVALID_JSON'}
    if not isinstance(data, dict):
        return {'state': 'ERROR', 'reason': 'INVALID_PAYLOAD'}
    if str(data.get('return_code')) != '0':
        # No-data text can also be embedded in a successful CLI JSON response.
        if NO_FILLS in combined:
            return {'state': 'EMPTY_REPORTED', 'count': 0}
        return {'state': 'ERROR', 'reason': 'API_NONZERO'}
    rows = data.get('result_list')
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        return {'state': 'ERROR', 'reason': 'UNEXPECTED_RESULT_LIST'}
    # No raw order records, account IDs, prices, or quantities are persisted.
    symbols = sorted({str(r.get('stk_cd', '')).strip().upper() for r in rows
                      if str(r.get('stk_cd', '')).strip().upper() in TARGET})
    return {'state': 'HAS_RECORDS' if rows else 'EMPTY',
            'count': len(rows), 'target_symbols_observed': symbols,
            'note': 'Records require manual review; row count is not unique order count' if rows else ''}


def local_status(path):
    if not path.exists():
        return {'state': 'ERROR', 'reason': 'DB_MISSING'}
    try:
        con = sqlite3.connect(f'file:{path.resolve()}?mode=ro', uri=True, timeout=10)
        try:
            rows = con.execute('SELECT state, COUNT(*) FROM step77_intents GROUP BY state').fetchall()
        finally:
            con.close()
        return {'state': 'HAS_RECORDS' if rows else 'EMPTY',
                'count': sum(count for _, count in rows),
                'states': {str(state): count for state, count in rows}}
    except (sqlite3.Error, OSError):
        return {'state': 'ERROR', 'reason': 'DB_READ_FAILED'}


def days_to_check(n, ny_now):
    days = []
    d = ny_now.date()
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d.strftime('%Y%m%d'))
        d -= timedelta(days=1)
    return days


def main():
    ap = argparse.ArgumentParser(description='Read-only recent daily fills audit; NEVER submits orders')
    ap.add_argument('command', choices=['check'])
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--db', default='step23_kiwoom_results/approval_orders.sqlite3')
    ap.add_argument('--weekdays', type=int, default=5)
    ap.add_argument('--confirm-real-read', action='store_true')
    args = ap.parse_args()
    if not 1 <= args.weekdays <= 10:
        ap.error('--weekdays must be between 1 and 10')
    if not args.confirm_real_read:
        ap.error('--confirm-real-read required; this authorizes read-only queries, NOT orders')
    now = datetime.now(ZoneInfo('America/New_York'))
    days = days_to_check(args.weekdays, now)
    daily = {day: query_fills(day, args.profile) for day in days}
    local = local_status(Path(args.db))
    errors = [day for day, result in daily.items() if result['state'] == 'ERROR']
    nonempty = [day for day, result in daily.items() if result['state'] == 'HAS_RECORDS']
    gates = {
        'daily_queries_valid': not errors,
        'sampled_days_no_fills': not errors and not nonempty,
        'local_guard_readable': local['state'] != 'ERROR',
        'historical_reconciliation_verified': False,
        'actual_fees_verified': False,
        'broker_linked_duplicate_guard_verified': False,
        'explicit_order_approval': False,
    }
    output = {
        'step': 82, 'mode': 'READ_ONLY', 'checked_at_ny': now.isoformat(),
        'sampled_weekdays': days, 'daily_fills': daily, 'local_guard': local,
        'gates': gates, 'order_execution': 'BLOCKED', 'orders_sent': 0,
        'caveats': [
            'Weekdays are not an exchange holiday calendar.',
            'This checks only the selected dates, not complete historical reconciliation.',
            'An empty response cannot establish absence of trades on unqueried dates.',
            'Broker and local orders cannot be matched without stable order identifiers and schema verification.',
            'No buy, sell, or --confirm broker command exists in this program.'
        ]
    }
    out = Path('step23_kiwoom_results/step82_historical_fills_redacted.json')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP82: READ-ONLY RECENT HISTORICAL FILLS AUDIT — BLOCKED')
    print('NY checked:', now.isoformat())
    for day, item in daily.items():
        print('Date', day, '|', item['state'], '| count:', item.get('count', 'N/A'),
              '| target symbols:', item.get('target_symbols_observed', []))
    print('Local guard:', local)
    for name, passed in gates.items():
        print('GATE', name, ':', 'PASS' if passed else 'BLOCKED')
    print('Status:', out)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')


if __name__ == '__main__':
    main()
