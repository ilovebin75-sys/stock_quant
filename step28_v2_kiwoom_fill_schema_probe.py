#!/usr/bin/env python3
"""STEP28 v2: read-only schema inspection. No orders, no raw account data output."""
import argparse
import json
import os
import shutil
import subprocess
import sys

COMMANDS = {
    'daily': ['overseas','accounts','order-fills-daily','--order','order-desc','--side','all'],
    'period': ['overseas','accounts','orders-by-period'],
    'today': ['overseas','accounts','order-fills-today','--side','all'],
}

def shape(value, depth=0):
    if depth >= 3:
        return type(value).__name__
    if isinstance(value, dict):
        return {str(k): shape(v, depth+1) for k,v in value.items() if str(k).lower() not in {'acct_no','account_no','acnt_no'}}
    if isinstance(value, list):
        return {'type':'list','count':len(value),'sample_schema':shape(value[0],depth+1) if value else None}
    return type(value).__name__

def main():
    p=argparse.ArgumentParser(description='Read-only Kiwoom order/fill schema probe')
    p.add_argument('--profile',default='quant_bin')
    p.add_argument('--from-date',required=True,help='YYYYMMDD')
    p.add_argument('--to-date',required=True,help='YYYYMMDD')
    p.add_argument('--timeout',type=int,default=30)
    p.add_argument('--confirm-real-read',action='store_true',required=True)
    a=p.parse_args()
    for d in (a.from_date,a.to_date):
        if len(d)!=8 or not d.isdigit(): p.error('Dates must be YYYYMMDD')
    if a.from_date>a.to_date:p.error('from-date must be <= to-date')
    cli=shutil.which('kiwoomcli')
    if not cli: p.error('kiwoomcli not found; export PATH="$HOME/.local/bin:$PATH"')
    for name,part in COMMANDS.items():
        cmd=[cli]+part
        if name=='period':cmd+=['--from',a.from_date,'--to',a.to_date]
        elif name=='daily':cmd+=['--date',a.to_date]
        cmd+=['--profile',a.profile,'--pages','1','--format','json']
        print('\n===',name,'===')
        try:
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=a.timeout)
            if r.returncode!=0:
                print('CLI_FAILED (no raw error printed to avoid account disclosure)')
                continue
            data=json.loads(r.stdout)
            if isinstance(data,dict):
                print('return_code:',repr(data.get('return_code')))
                print('return_msg_present:',bool(data.get('return_msg')))
            print('RESPONSE_SCHEMA_ONLY:')
            print(json.dumps(shape(data),ensure_ascii=False,indent=2))
        except (subprocess.TimeoutExpired,ValueError) as exc:
            print('READ_FAILED:',type(exc).__name__)
    print('\nSTEP28 v2: SCHEMA_ONLY; fills NOT reconciled; execution BLOCKED; no orders sent.')

if __name__=='__main__':main()
