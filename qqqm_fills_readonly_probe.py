#!/usr/bin/env python3
"""QQQM-only broker daily fills metadata probe. Read-only, no order calls or persistence."""
import argparse
import datetime as dt
import json
import re
import shutil
import subprocess

FIELDS = {
    'symbol': ('stk_cd', 'symbol', 'ticker', 'pdno', 'ovrs_pdno', 'item_code'),
    'quantity': ('cntr_qty', 'fill_qty', 'filled_qty', 'exec_qty', 'qty', 'ord_qty', 'ft_ccld_qty'),
    'price': ('cntr_pric', 'cntr_price', 'fill_price', 'exec_price', 'avg_pric', 'ft_ccld_unpr3'),
    'side': ('buy_sell_gb', 'sll_buy_dvsn_cd', 'side', 'trde_tp', 'ord_dvsn', 'buy_sell'),
    'date': ('cntr_dt', 'fill_date', 'ord_dt', 'date', 'trde_dt'),
    'time': ('cntr_tm', 'fill_time', 'ord_tm', 'time'),
}
DENY = ('acnt', 'account', 'token', 'secret', 'password', 'passwd', 'auth', 'phone', 'email', 'name', 'id', 'ord_no', 'order_no', 'cntr_no', 'exec_no', 'cust', 'user')

def safe_fields(row):
    out = {}
    for label, keys in FIELDS.items():
        for key in keys:
            if key in row and not any(bad in key.lower() for bad in DENY):
                v = row[key]
                if isinstance(v, (int, float, str)) and len(str(v)) <= 40:
                    out[label] = str(v)
                    break
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--profile', choices=['quant_bin'], default='quant_bin')
    ap.add_argument('--from-date', required=True)
    ap.add_argument('--to-date', required=True)
    ap.add_argument('--confirm-real-read', action='store_true')
    args = ap.parse_args()
    if not args.confirm_real_read:
        ap.error('requires --confirm-real-read')
    try:
        start = dt.datetime.strptime(args.from_date, '%Y%m%d').date()
        end = dt.datetime.strptime(args.to_date, '%Y%m%d').date()
    except ValueError:
        ap.error('date format YYYYMMDD')
    if end < start or (end-start).days > 6 or end > dt.datetime.now(dt.timezone.utc).date():
        ap.error('choose valid past/current range <= 7 calendar days')
    exe = shutil.which('kiwoomcli')
    if not exe:
        ap.error('kiwoomcli not on PATH')
    print('QQQM FILL PROBE | READ ONLY | EXECUTION BLOCKED')
    day = start
    while day <= end:
        argv = [exe, 'overseas', 'accounts', 'order-fills-daily', '--date', day.strftime('%Y%m%d'), '--order', 'filled-desc', '--side', 'all', '--profile', args.profile, '--format', 'json']
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=25, check=False)
            if p.returncode:
                # Never echo raw stderr: it may include account details.
                print(day, 'ENDPOINT_NONZERO', 'exit=', p.returncode, 'no-fills status NOT independently verified')
            else:
                data = json.loads(p.stdout)
                if not isinstance(data, dict) or str(data.get('return_code')) != '0' or not isinstance(data.get('result_list'), list):
                    print(day, 'UNVERIFIED_RESPONSE')
                else:
                    rows = data['result_list']
                    print(day, 'SUCCESS_ROWS', len(rows))
                    for index, row in enumerate(rows):
                        if not isinstance(row, dict):
                            print('  row', index, 'UNVERIFIED_SHAPE')
                            continue
                        safe = safe_fields(row)
                        if safe.get('symbol', '').upper() == 'QQQM':
                            print('  QQQM_ROW', index, json.dumps(safe, ensure_ascii=False))
                        elif 'symbol' not in safe:
                            print('  ROW_SYMBOL_UNRECOGNIZED', index, 'candidate_keys=', [k for k in row.keys() if not any(b in k.lower() for b in DENY)][:30])
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
            print(day, 'UNVERIFIED_QUERY_FAILURE')
        day += dt.timedelta(days=1)
    print('No orders sent. No account identifiers or raw API payload saved.')

if __name__ == '__main__':
    main()
