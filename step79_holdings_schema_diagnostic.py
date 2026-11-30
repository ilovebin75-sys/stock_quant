#!/usr/bin/env python3
"""STEP79: read-only diagnostic of Kiwoom holdings schema. NEVER places orders."""
import argparse, json, subprocess, re
from datetime import datetime
from zoneinfo import ZoneInfo

TARGET={'TSLA','NVDA','QQQ','SMR'}
CANDIDATE_KEYS=('stk_cd','stk_code','stock_code','symbol','ticker','ovrs_pdno','pdno','item_cd','code','stock_cd','isu_cd')

def main():
    ap=argparse.ArgumentParser(description='Read-only holdings schema diagnostic. No orders.')
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    args=ap.parse_args()
    if not args.confirm_real_read: ap.error('Requires --confirm-real-read (read-only; NOT trading approval)')
    cmd=['kiwoomcli','overseas','accounts','balance','--pages','0','--profile',args.profile,'--format','json']
    try: p=subprocess.run(cmd,capture_output=True,text=True,timeout=45)
    except (OSError,subprocess.TimeoutExpired) as e:
        print('BLOCKED: CLI failed:',type(e).__name__);return
    if p.returncode!=0:
        print('BLOCKED: balance command returned nonzero. Raw output hidden.');return
    try: data=json.loads(p.stdout)
    except ValueError:
        print('BLOCKED: invalid JSON. Raw output hidden.');return
    if not isinstance(data,dict) or str(data.get('return_code'))!='0' or not isinstance(data.get('result_list'),list):
        print('BLOCKED: unexpected balance response. Raw output hidden.');return
    rows=data['result_list']
    print('STEP79: READ-ONLY HOLDINGS SCHEMA DIAGNOSTIC')
    print('NY:',datetime.now(ZoneInfo('America/New_York')).isoformat())
    print('Holdings rows:',len(rows))
    for i,row in enumerate(rows):
        if not isinstance(row,dict):
            print('row',i,'unexpected row type');continue
        # Print only generic field names, never raw account details or arbitrary values.
        print('row',i,'field_names:',', '.join(sorted(row.keys())))
        recognized=[]
        for k,v in row.items():
            if not isinstance(v,(str,int,float)):continue
            token=str(v).strip().upper()
            # Only disclose symbols from the explicit allowlist, not account IDs, quantities, or arbitrary strings.
            if token in TARGET: recognized.append((k,token))
        print('row',i,'recognized_target_or_SMR:',recognized or 'NONE (schema mapping needed)')
        for key in CANDIDATE_KEYS:
            if key in row:
                val=str(row[key]).strip().upper()
                print('row',i,'candidate',key,'=',val if val in TARGET else '[REDACTED/UNRECOGNIZED]')
    print('GATE holdings_symbol_mapping:', 'PASS' if rows and all(any(str(v).strip().upper() in TARGET for v in row.values() if isinstance(v,(str,int,float))) for row in rows if isinstance(row,dict)) else 'BLOCKED')
    print('GATE historical_reconciliation: BLOCKED')
    print('GATE actual_fees: BLOCKED')
    print('GATE broker_linked_duplicate_guard: BLOCKED')
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')

if __name__=='__main__':main()
