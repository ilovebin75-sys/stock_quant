#!/usr/bin/env python3
"""STEP80: strict, read-only Kiwoom holdings mapping and broker snapshot. NEVER sends orders."""
import argparse
import json
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TARGET = ('TSLA', 'NVDA', 'QQQ')
KNOWN_OTHER = ('SMR',)
NO_OPEN = '해당 계좌의미체결내역이 없습니다'
NO_FILLS = '해당 계좌의 체결내역이 없습니다'


def call(parts, profile, empty_marker=None):
    cmd = ['kiwoomcli', 'overseas', 'accounts', *parts, '--profile', profile, '--format', 'json']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, 'COMMAND_' + type(exc).__name__
    raw = (proc.stdout or '') + '\n' + (proc.stderr or '')
    if proc.returncode != 0:
        if empty_marker and empty_marker in raw:
            return [], 'EMPTY_REPORTED'
        return None, 'COMMAND_FAILED'
    try:
        data = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return None, 'INVALID_JSON'
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return None, 'API_ERROR'
    rows = data.get('result_list')
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None, 'INVALID_ROWS'
    return rows, 'OK'


def parse_holdings(rows):
    counts = {symbol: 0 for symbol in TARGET}
    other = []
    errors = []
    for i, row in enumerate(rows):
        symbol = row.get('stk_cd')
        if not isinstance(symbol, str) or not symbol.strip():
            errors.append(f'row_{i}_missing_stk_cd')
            continue
        symbol = symbol.strip().upper()
        raw_qty = row.get('qty')
        if raw_qty is None:
            errors.append(f'row_{i}_missing_qty')
            continue
        try:
            quantity = int(str(raw_qty).strip().replace(',', ''))
            if str(raw_qty).strip().replace(',', '') not in (str(quantity), '+' + str(quantity)):
                raise ValueError('noninteger')
            if quantity < 0:
                raise ValueError('negative')
        except (ValueError, TypeError):
            errors.append(f'row_{i}_invalid_qty')
            continue
        if symbol in counts:
            counts[symbol] += quantity
        elif symbol in KNOWN_OTHER:
            other.append({'symbol': symbol, 'qty': quantity})
        else:
            # Do not disclose arbitrary symbols from an account; require manual inspection.
            other.append({'symbol': 'OTHER_REDACTED', 'qty': quantity})
    return counts, other, errors


def local_guard(db):
    if not db.exists():
        return None, 'DB_MISSING'
    try:
        con = sqlite3.connect(f'file:{db.resolve()}?mode=ro', uri=True, timeout=10)
        try:
            rows = con.execute('SELECT state, COUNT(*) FROM step77_intents GROUP BY state').fetchall()
        finally:
            con.close()
        return {'count': sum(n for _, n in rows), 'states': dict(rows)}, 'OK'
    except (sqlite3.Error, OSError):
        return None, 'DB_READ_FAILED'


def main():
    ap = argparse.ArgumentParser(description='STEP80 strict read-only holdings and reconciliation snapshot')
    ap.add_argument('command', choices=['check'])
    ap.add_argument('--profile', default='quant_bin')
    ap.add_argument('--db', default='step23_kiwoom_results/approval_orders.sqlite3')
    ap.add_argument('--confirm-real-read', action='store_true')
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('--confirm-real-read required: READ ONLY, NOT approval to trade')
    ny = datetime.now(ZoneInfo('America/New_York'))
    holdings, hs = call(['balance', '--pages', '0'], args.profile)
    open_orders, os = call(['open-orders', '--pages', '0'], args.profile, NO_OPEN)
    fills, fs = call(['order-fills-daily', '--date', ny.strftime('%Y%m%d'), '--order', 'order-desc', '--side', 'all', '--pages', '0'], args.profile, NO_FILLS)
    guard, gs = local_guard(Path(args.db))
    counts, others, errors = parse_holdings(holdings) if holdings is not None else (None, None, ['holdings_query_failed'])
    gates = {
        'holdings_schema_and_quantity': hs == 'OK' and not errors,
        'target_holdings_zero': counts is not None and all(v == 0 for v in counts.values()) and not errors,
        'open_orders_snapshot_clear': open_orders is not None and len(open_orders) == 0,
        'today_fills_snapshot_clear': fills is not None and len(fills) == 0,
        'local_guard_empty': gs == 'OK' and guard['count'] == 0,
        'historical_reconciliation_verified': False,
        'actual_fees_verified': False,
        'broker_linked_duplicate_guard_verified': False,
        'explicit_order_approval': False,
    }
    output = {
        'step': 80, 'mode': 'READ_ONLY', 'ny_checked': ny.isoformat(),
        'holdings_query': hs, 'target_holdings': counts, 'other_holdings': others,
        'holdings_errors': errors, 'open_orders': {'status': os, 'count': len(open_orders) if open_orders is not None else None},
        'fills_today': {'status': fs, 'count': len(fills) if fills is not None else None},
        'local_guard': {'status': gs, 'summary': guard}, 'gates': gates,
        'status': 'BLOCKED', 'orders_sent': 0,
        'note': 'Read-only snapshot. No historical reconciliation or trading permission.'
    }
    path = Path('step23_kiwoom_results/step80_corrected_holdings_redacted.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP80: BLOCKED (READ-ONLY CORRECTED HOLDINGS CHECK)')
    print('New York:', ny.isoformat())
    print('Holdings query:', hs, '| target:', counts, '| other:', others, '| errors:', errors)
    print('Open orders:', os, 'count:', len(open_orders) if open_orders is not None else 'UNKNOWN')
    print('Fills today:', fs, 'count:', len(fills) if fills is not None else 'UNKNOWN')
    print('Local guard:', gs, guard)
    for key, ok in gates.items():
        print('GATE', key, ':', 'PASS' if ok else 'BLOCKED')
    print('Status:', path)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')


if __name__ == '__main__':
    main()
