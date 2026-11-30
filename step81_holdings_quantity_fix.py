#!/usr/bin/env python3
"""STEP81: READ-ONLY Kiwoom holdings quantity diagnostic; NEVER places orders."""
import argparse
import json
import subprocess
from decimal import Decimal, InvalidOperation
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TARGET = ('TSLA', 'NVDA', 'QQQ')

def parse_qty(raw):
    if raw is None or isinstance(raw, bool):
        raise ValueError('missing_or_boolean')
    if not isinstance(raw, (str, int, float, Decimal)):
        raise ValueError('unexpected_type')
    s = str(raw).strip().replace(',', '')
    if not s:
        raise ValueError('empty')
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError('not_numeric') from exc
    if not d.is_finite() or d < 0:
        raise ValueError('invalid_number')
    if d != d.to_integral_value():
        raise ValueError('fractional_quantity_requires_review')
    return int(d)

def self_test():
    for raw, expected in [('1', 1), ('1.0000', 1), ('0001.000000', 1), ('1,000.00', 1000), (0, 0), ('0.000', 0)]:
        assert parse_qty(raw) == expected, raw
    for raw in ['1.5', '-1', 'NaN', 'Infinity', '', None, True]:
        try:
            parse_qty(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f'unsafe quantity accepted: {raw!r}')
    print('SELF-TEST: PASS (integer-valued decimals accepted; unsafe values blocked)')

def main():
    p = argparse.ArgumentParser(description='Read-only holdings quantity mapping check')
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--self-test', action='store_true')
    args = p.parse_args()
    if args.self_test:
        self_test()
        if not args.confirm_real_read:
            return
    if not args.confirm_real_read:
        p.error('Read-only account query requires --confirm-real-read')
    cmd = ['kiwoomcli', 'overseas', 'accounts', 'balance', '--pages', '0', '--profile', args.profile, '--format', 'json']
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=45, check=False)
        payload = json.loads(result.stdout)
        if result.returncode != 0 or not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
            raise ValueError('broker_query_failed')
        rows = payload.get('result_list')
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise ValueError('invalid_result_list')
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        print('STEP81: BLOCKED | holdings query/format failed:', type(exc).__name__)
        print('NO ORDERS SENT')
        raise SystemExit(1)
    target = {s: 0 for s in TARGET}
    others = []
    issues = []
    diagnostics = []
    for i, row in enumerate(rows):
        sym = row.get('stk_cd')
        if not isinstance(sym, str) or not sym.strip():
            issues.append(f'row_{i}_missing_symbol')
            continue
        sym = sym.strip().upper()
        raw = row.get('qty')
        info = {'row': i, 'symbol': sym if sym in (*TARGET, 'SMR') else 'OTHER_REDACTED',
                'qty_type': type(raw).__name__, 'qty_format': 'decimal' if raw is not None and '.' in str(raw) else 'integer_or_other',
                'poss_qty_present': row.get('poss_qty') is not None}
        try:
            qty = parse_qty(raw)
            info['parsed_qty'] = qty
        except ValueError as exc:
            issues.append(f'row_{i}_invalid_qty:{exc}')
            info['parsed_qty'] = None
            diagnostics.append(info)
            continue
        diagnostics.append(info)
        if sym in target:
            target[sym] += qty
        else:
            others.append({'symbol': info['symbol'], 'qty': qty})
    gates = {'holdings_qty_mapping': not issues, 'target_holdings_zero': not issues and all(x == 0 for x in target.values()),
             'historical_reconciliation': False, 'actual_fees': False, 'broker_linked_duplicate_guard': False,
             'explicit_order_approval': False}
    output = {'step': 81, 'mode': 'READ_ONLY', 'ny_checked': datetime.now(ZoneInfo('America/New_York')).isoformat(),
              'target_holdings': target, 'other_holdings': others, 'diagnostics': diagnostics,
              'issues': issues, 'gates': gates, 'order_execution': 'BLOCKED', 'orders_sent': 0}
    out = Path('step23_kiwoom_results/step81_holdings_quantity_redacted.json')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP81: READ-ONLY HOLDINGS QUANTITY CHECK')
    print('Holdings:', target, '| other:', others)
    print('Quantity diagnostics:', diagnostics)
    print('Issues:', issues)
    for k, v in gates.items():
        print('GATE', k, ':', 'PASS' if v else 'BLOCKED')
    print('Status:', out)
    print('ORDER EXECUTION: BLOCKED — NO ORDERS SENT')

if __name__ == '__main__':
    main()
