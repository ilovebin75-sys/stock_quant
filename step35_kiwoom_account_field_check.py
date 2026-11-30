#!/usr/bin/env python3
"""STEP35: read-only account field validation. No order endpoints, no approval."""
import argparse, json, os, shutil, subprocess
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from pathlib import Path

OUT=Path('step23_kiwoom_results/step35_account_check_redacted.json')
TARGET=('TSLA','NVDA','QQQ')

def dec(x):
    d=Decimal(str(x).replace(',','').strip())
    if not d.is_finite(): raise ValueError('non-finite numeric field')
    return d

def query(name, profile, timeout):
    exe=shutil.which('kiwoomcli')
    if not exe: return None,'CLI_NOT_FOUND'
    args=[exe,'overseas','accounts',name,'--profile',profile,'--format','json']
    try:
        p=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=timeout)
    except (OSError,subprocess.TimeoutExpired): return None,'CLI_FAILED_OR_TIMEOUT'
    if p.returncode: return None,'CLI_EXIT_NONZERO'  # Never interpret as empty orders
    try: obj=json.loads(p.stdout)
    except ValueError: return None,'INVALID_JSON'
    if not isinstance(obj,dict) or str(obj.get('return_code'))!='0': return None,'API_NOT_SUCCESS'
    return obj,'SUCCESS'

def inspect_balance(obj):
    rows=obj.get('result_list')
    if not isinstance(rows,list): return 'UNVERIFIED','missing result_list'
    seen={s:[] for s in TARGET}
    for r in rows:
        if not isinstance(r,dict): return 'UNVERIFIED','unexpected row'
        code=str(r.get('stk_cd','')).strip().upper()
        # Do not infer symbol from company name; market prefixes/suffixes need manual mapping.
        if code in seen:
            try:
                qty=dec(r['qty'])
                if qty<0: raise ValueError()
            except (ValueError,KeyError,InvalidOperation): return 'UNVERIFIED','invalid target qty'
            seen[code].append(qty)
    # If target code not present, we cannot guarantee the broker uses plain ticker codes.
    # Therefore only nonzero, explicit matches can be confirmed; absence is not zero proof.
    if any(seen.values()):
        if any(sum(seen[s],Decimal(0))>0 for s in TARGET): return 'TARGET_POSITION_PRESENT','explicit ticker match; shares not exported'
        return 'UNVERIFIED','matched rows show zero, but full symbol mapping not confirmed'
    return 'UNVERIFIED','no exact ticker matches; symbol mapping not confirmed'

def inspect_cash(obj, planned):
    rows=obj.get('result_list')
    if not isinstance(rows,list): return 'UNVERIFIED','missing result_list'
    usd=[r for r in rows if isinstance(r,dict) and str(r.get('crnc_code','')).strip().upper()=='USD']
    if len(usd)!=1: return 'UNVERIFIED','USD currency row not uniquely identified'
    try:
        available=dec(usd[0]['fc_ord_alowa'])
        if available<0: return 'UNVERIFIED','negative USD order allowance'
    except (ValueError,KeyError,InvalidOperation): return 'UNVERIFIED','invalid USD order allowance'
    if planned is None: return 'USD_FIELD_PARSED','amount intentionally not exported; planned amount not verified'
    return ('SUFFICIENT_INDICATIVE' if available>=planned else 'INSUFFICIENT_INDICATIVE'), 'USD order allowance compared to indicative plan; no cash amount exported'

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=['check'])
    ap.add_argument('--profile',default='quant_bin',choices=['quant_bin'])
    ap.add_argument('--confirm-real-read',action='store_true')
    ap.add_argument('--timeout',type=int,default=30)
    args=ap.parse_args()
    if not 5<=args.timeout<=120: ap.error('timeout must be 5..120')
    if not args.confirm_real_read: ap.error('Explicit --confirm-real-read required for read-only account queries')
    checks={}; blockers=['Open orders not verified: nonzero CLI exit is never interpreted as empty',
        'Historical fills and cumulative strategy spending not reconciled',
        'Ticker symbol mapping not verified (stk_cd may not equal US ticker)',
        'US market holidays, quote timestamps, real fees and live prices not verified',
        'NO real-order execution path exists']
    planned=None
    path=Path('step23_kiwoom_results/step32_integer_optimized_redacted.json')
    if path.exists():
        try:
            x=json.loads(path.read_text(encoding='utf-8'))
            if x.get('step')==32 and x.get('status')=='REVIEW_ONLY':
                planned=dec(x['details']['estimated_total_usd'])
                if planned<=0 or planned>Decimal('3000'): planned=None
        except (ValueError,KeyError,TypeError,InvalidOperation): pass
    checks['plan_total']='VALID_LOCAL_ESTIMATE' if planned is not None else 'UNVERIFIED'
    for endpoint in ('balance','cash','open-orders','order-fills-today'):
        obj,code=query(endpoint,args.profile,args.timeout)
        if code!='SUCCESS':
            checks[endpoint]=code
            continue
        if endpoint=='balance':
            checks[endpoint],_ =inspect_balance(obj)
        elif endpoint=='cash':
            checks[endpoint],_=inspect_cash(obj,planned)
        elif endpoint=='open-orders':
            rows=obj.get('result_list')
            checks[endpoint]='EMPTY_EXPLICIT_SUCCESS' if rows==[] else ('OPEN_ORDERS_PRESENT' if isinstance(rows,list) and len(rows)>0 else 'UNVERIFIED')
        else:
            rows=obj.get('result_list')
            checks[endpoint]='EMPTY_TODAY_ONLY' if rows==[] else ('FILLS_TODAY_PRESENT' if isinstance(rows,list) and rows else 'UNVERIFIED')
    result={'step':35,'status':'REVIEW_ONLY','checked_utc':datetime.now(timezone.utc).isoformat(),
        'execution_approved':False,'real_orders_enabled':False,'checks':checks,'blockers':blockers,
        'privacy':'No account numbers, balances, amounts, or raw API payloads are stored.'}
    OUT.parent.mkdir(exist_ok=True)
    tmp=OUT.with_suffix('.tmp'); tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    os.chmod(tmp,0o600); os.replace(tmp,OUT)
    print('STEP35: REVIEW_ONLY')
    for k,v in checks.items(): print(f'{k}: {v}')
    print('Status:',OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__': main()
