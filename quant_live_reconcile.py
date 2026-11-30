#!/usr/bin/env python3
"""Kiwoom live order reconciliation: read-only; never sends or changes orders.
Run in ~/stock_quant. Exit codes: 0 all expected fills, 2 pending, 3 mismatch/error.
"""
import json, subprocess, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

CLI = str(Path.home() / '.local/bin/kiwoomcli')
PROFILE = 'quant_bin'
EXPECTED = {'TSLA': 2, 'NVDA': 4, 'QQQ': 1}
ORDER_NO = '000056897'
STATE = Path('live_state/volcap45_reconciliation.json')

def query(name):
    cmd = [CLI, 'overseas', 'accounts', name, '--pages', '0', '--profile', PROFILE, '--format', 'json'] if name != 'cash' else [CLI, 'overseas', 'accounts', 'cash', '--profile', PROFILE, '--format', 'json']
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
    msg = (r.stdout + '\n' + r.stderr).strip()
    if name == 'open-orders' and r.returncode and '571758' in msg and '미체결내역이 없습니다' in msg:
        return {'result_list': []}
    if r.returncode:
        raise RuntimeError(f'{name} failed: {msg[:300]}')
    d = json.loads(r.stdout)
    if d.get('return_code', 0) != 0:
        raise RuntimeError(f'{name}: {d.get("return_msg", "broker error")}')
    return d

def main():
    balance = query('balance')
    orders = query('open-orders')
    cash = query('cash')
    # Kiwoom sometimes reports qty=0 for same-day fills while poss_qty and
    # tdy_cntr_buyq reflect the filled shares. Do not sum these fields.
    holdings = {}
    raw = {}
    for item in balance.get('result_list', []):
        s = item['stk_cd']
        fields = {k: int(item.get(k, 0) or 0) for k in ('qty', 'poss_qty', 'tdy_cntr_buyq', 'pred_cntr_buyq')}
        raw[s] = fields
        holdings[s] = max(fields['qty'], fields['poss_qty'])
    pending = []
    for item in orders.get('result_list', []):
        remain = int(item.get('ord_remnq', 0) or 0)
        if remain > 0:
            pending.append({'symbol': item.get('stk_cd'), 'order_no': item.get('ord_no'),
                            'remaining': remain, 'filled': int(item.get('cntr_qty', 0) or 0),
                            'order_qty': int(item.get('ord_qty', 0) or 0),
                            'limit': item.get('ord_uv'), 'side': item.get('slby_tp_nm'),
                            'status': item.get('ord_stat')})
    nvda_orders = [o for o in pending if o['symbol'] == 'NVDA']
    mismatches = {s: {'expected': n, 'observed': holdings.get(s, 0)} for s, n in EXPECTED.items()
                  if s != 'NVDA' and holdings.get(s, 0) != n}
    if any(o['symbol'] != 'NVDA' for o in pending):
        status = 'STOP_UNEXPECTED_OPEN_ORDER'
    elif mismatches:
        status = 'STOP_UNEXPECTED_HOLDINGS'
    elif holdings.get('NVDA', 0) == 4 and not nvda_orders:
        status = 'ALL_EXPECTED_HOLDINGS_PRESENT'
    elif len(nvda_orders) == 1 and nvda_orders[0]['order_no'] == ORDER_NO and nvda_orders[0]['side'] == '매수':
        status = 'NVDA_EXISTING_BUY_ORDER_PENDING_DO_NOT_REORDER'
    elif not nvda_orders and holdings.get('NVDA', 0) < 4:
        status = 'NVDA_ORDER_NOT_OPEN_REVIEW_ORDER_HISTORY_BEFORE_ACTION'
    else:
        status = 'STOP_NVDA_STATE_AMBIGUOUS'
    usd = next((x for x in cash.get('result_list', []) if x.get('crnc_code') == 'USD'), {})
    report = {'time_ny': datetime.now(ZoneInfo('America/New_York')).isoformat(),
              'status': status, 'holdings': holdings, 'balance_fields': raw,
              'expected': EXPECTED, 'open_orders': pending,
              'usd_orderable_cash': usd.get('fc_ord_alowa'),
              'smr_untouched_by_script': True, 'orders_sent': False}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if status == 'ALL_EXPECTED_HOLDINGS_PRESENT' else 2 if status == 'NVDA_EXISTING_BUY_ORDER_PENDING_DO_NOT_REORDER' else 3

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print('STOP:', str(e), file=sys.stderr)
        sys.exit(3)
