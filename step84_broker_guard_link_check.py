#!/usr/bin/env python3
"""STEP84: Read-only broker snapshot + SQLite guard gate. NEVER places orders."""
import argparse
import json
import re
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TARGET = ('TSLA', 'NVDA', 'QQQ')
EMPTY_ERRORS = {
    'open_orders': '해당 계좌의미체결내역이 없습니다',
    'fills_today': '해당 계좌의 체결내역이 없습니다',
}

def broker_read(kind, args, profile):
    cmd = ['kiwoomcli', 'overseas', 'accounts', *args, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'state': 'ERROR', 'reason': type(exc).__name__}
    raw = (p.stdout or '') + '\n' + (p.stderr or '')
    try:
        payload = json.loads(p.stdout)
    except (TypeError, ValueError):
        payload = None
    if p.returncode != 0 or not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        # Only treat the known account-no-data response as empty; other failures block.
        if kind in EMPTY_ERRORS and '[2000]' in raw and EMPTY_ERRORS[kind] in raw:
            return {'state': 'EMPTY_REPORTED', 'count': 0}
        return {'state': 'ERROR', 'reason': 'BROKER_QUERY_FAILED'}
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        return {'state': 'ERROR', 'reason': 'UNEXPECTED_SCHEMA'}
    if kind == 'holdings':
        parsed = {}
        for r in rows:
            if not isinstance(r, dict):
                return {'state': 'ERROR', 'reason': 'INVALID_HOLDING_ROW'}
            symbol = str(r.get('stk_cd', '')).strip().upper()
            raw_qty = str(r.get('qty', '')).strip().replace(',', '')
            if not re.fullmatch(r'\+?\d+(?:\.0+)?', raw_qty) or not symbol:
                return {'state': 'ERROR', 'reason': 'INVALID_HOLDING_SYMBOL_OR_QTY'}
            parsed[symbol] = parsed.get(symbol, 0) + int(float(raw_qty))
        return {'state': 'OK', 'count': len(rows), 'targets': {s: parsed.get(s, 0) for s in TARGET},
                'other_symbols': sorted(s for s in parsed if s not in TARGET)}
    # Do not expose raw order/fill details, but fail closed on any records.
    return {'state': 'EMPTY' if not rows else 'HAS_RECORDS', 'count': len(rows)}

def guard_read(db):
    if not db.is_file():
        return {'state': 'ERROR', 'reason': 'DB_MISSING'}
    con = None
    try:
        con = sqlite3.connect(f'file:{db.resolve()}?mode=ro', uri=True, timeout=10)
        rows = con.execute('SELECT state, COUNT(*) FROM step77_intents GROUP BY state').fetchall()
        total = sum(n for _, n in rows)
        return {'state': 'EMPTY' if total == 0 else 'HAS_RECORDS', 'count': total,
                'states': {str(s): n for s, n in rows}}
    except (sqlite3.Error, OSError):
        return {'state': 'ERROR', 'reason': 'DB_READ_FAILED'}
    finally:
        if con is not None:
            con.close()

def main():
    p = argparse.ArgumentParser(description='STEP84 READ-ONLY broker/local guard check; orders always BLOCKED')
    p.add_argument('command', choices=['check'])
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--db', default='step23_kiwoom_results/approval_orders.sqlite3')
    p.add_argument('--confirm-real-read', action='store_true')
    args = p.parse_args()
    if not args.confirm_real_read:
        p.error('--confirm-real-read is required; it permits READS ONLY, not orders')
    ny = datetime.now(ZoneInfo('America/New_York'))
    day = ny.strftime('%Y%m%d')
    results = {
        'holdings': broker_read('holdings', ['balance', '--pages', '0'], args.profile),
        'open_orders': broker_read('open_orders', ['open-orders', '--pages', '0'], args.profile),
        'fills_today': broker_read('fills_today', ['order-fills-daily', '--date', day, '--order', 'order-desc', '--side', 'all', '--pages', '0'], args.profile),
        'local_guard': guard_read(Path(args.db)),
    }
    h, o, f, g = (results[k] for k in ('holdings', 'open_orders', 'fills_today', 'local_guard'))
    gates = {
        'holdings_parsed': h['state'] == 'OK',
        'target_holdings_zero': h['state'] == 'OK' and all(v == 0 for v in h['targets'].values()),
        'broker_open_orders_clear': o['state'] in ('EMPTY', 'EMPTY_REPORTED'),
        'broker_today_fills_clear': f['state'] in ('EMPTY', 'EMPTY_REPORTED'),
        'local_guard_empty': g['state'] == 'EMPTY',
        'broker_linked_duplicate_guard_verified': False,
        'historical_reconciliation_verified': False,
        'actual_fees_independently_verified': False,
        'live_quote_freshness_verified': False,
        'explicit_order_approval': False,
    }
    output = {'step': 84, 'mode': 'READ_ONLY', 'ny_checked': ny.isoformat(), 'results': results,
              'gates': gates, 'overall': 'BLOCKED', 'orders_sent': 0,
              'note': 'Snapshot only. Broker-linked idempotency, fees, historical audit and approval remain unverified.'}
    out = Path('step23_kiwoom_results/step84_broker_guard_link_redacted.json')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP84: READ-ONLY BROKER + LOCAL GUARD CHECK — BLOCKED')
    print('NY:', ny.isoformat())
    for key, value in results.items():
        print(key + ':', json.dumps(value, ensure_ascii=False))
    for key, value in gates.items():
        print('GATE', key, ':', 'PASS' if value else 'BLOCKED')
    print('Status:', out)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')

if __name__ == '__main__':
    main()
