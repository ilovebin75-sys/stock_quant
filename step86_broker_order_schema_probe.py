#!/usr/bin/env python3
"""STEP86: Read-only broker order/fill response schema probe. NEVER submits orders."""
import argparse
import json
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

EMPTY_MESSAGES = {
    'open_orders': '해당 계좌의미체결내역이 없습니다',
    'fills_today': '해당 계좌의 체결내역이 없습니다',
}


def inspect(kind, argv, profile):
    cmd = ['kiwoomcli', 'overseas', 'accounts', *argv, '--profile', profile, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {'state': 'ERROR', 'reason': type(e).__name__}
    raw = (p.stdout or '') + '\n' + (p.stderr or '')
    try:
        data = json.loads(p.stdout)
    except (TypeError, ValueError):
        data = None
    if p.returncode != 0 or not isinstance(data, dict) or str(data.get('return_code')) != '0':
        if '[2000]' in raw and EMPTY_MESSAGES[kind] in raw:
            return {'state': 'EMPTY_REPORTED', 'row_count': 0, 'schema_observed': False}
        return {'state': 'ERROR', 'reason': 'UNRECOGNIZED_BROKER_RESPONSE'}
    rows = data.get('result_list')
    if not isinstance(rows, list):
        return {'state': 'ERROR', 'reason': 'RESULT_LIST_NOT_ARRAY',
                'top_level_field_names': sorted(str(k) for k in data)}
    result = {'state': 'EMPTY' if not rows else 'HAS_RECORDS', 'row_count': len(rows),
              'schema_observed': bool(rows),
              'top_level_field_names': sorted(str(k) for k in data)}
    if rows:
        if not all(isinstance(row, dict) for row in rows):
            return {'state': 'ERROR', 'reason': 'NON_OBJECT_ROW'}
        # Names only: never expose order numbers, account IDs, prices, quantities, or other values.
        result['first_row_field_names'] = sorted(str(k) for k in rows[0])
        result['row_shapes_consistent'] = all(set(r) == set(rows[0]) for r in rows)
    return result


def main():
    parser = argparse.ArgumentParser(description='Read-only broker schema probe; live orders ALWAYS BLOCKED')
    parser.add_argument('--profile', default='quant_bin')
    parser.add_argument('--confirm-real-read', action='store_true')
    parser.add_argument('--out', default='step23_kiwoom_results/step86_broker_schema_redacted.json')
    args = parser.parse_args()
    if not args.confirm_real_read:
        parser.error('Read-only consent required: --confirm-real-read')
    now = datetime.now(ZoneInfo('America/New_York'))
    day = now.strftime('%Y%m%d')
    result = {
        'step': 86, 'mode': 'READ_ONLY', 'ny_checked': now.isoformat(),
        'open_orders': inspect('open_orders', ['open-orders', '--pages', '0'], args.profile),
        'fills_today': inspect('fills_today', ['order-fills-daily', '--date', day, '--order', 'order-desc', '--side', 'all', '--pages', '0'], args.profile),
        'gates': {
            'broker_order_schema_verified': False,
            'broker_linked_duplicate_guard_verified': False,
            'historical_reconciliation_verified': False,
            'actual_fees_independently_verified': False,
            'live_quote_freshness_verified': False,
            'explicit_live_order_approval': False,
            'real_order_execution': False,
        },
        'orders_sent': 0,
        'note': 'No-data responses cannot reveal record field schema. Read-only snapshots cannot prove broker-linked idempotency.'
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP86: READ-ONLY BROKER ORDER/FILL SCHEMA PROBE — BLOCKED')
    print('NY:', now.isoformat())
    for k in ('open_orders', 'fills_today'):
        print(k + ':', json.dumps(result[k], ensure_ascii=False))
    for k, v in result['gates'].items():
        print('GATE', k, ':', 'PASS' if v else 'BLOCKED')
    print('Status:', out)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')


if __name__ == '__main__':
    main()
