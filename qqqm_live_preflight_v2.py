#!/usr/bin/env python3
"""QQQM live preflight: read-only broker checks, NEVER submits orders."""
import json, subprocess, sys, shutil, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROFILE='quant_bin'
CLI=shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')

def call(label, args):
    try:
        p=subprocess.run([CLI,'overseas','accounts',*args,'--profile',PROFILE],capture_output=True,text=True,timeout=35)
        raw=p.stdout.strip()
        try:
            obj=json.loads(raw)
        except json.JSONDecodeError:
            obj=None
        return {'exit_code':p.returncode,'data':obj,'raw_error':(p.stderr or raw)[-350:] if obj is None else ''}
    except Exception as e:
        return {'exit_code':-1,'data':None,'raw_error':type(e).__name__+': '+str(e)}

def d(v):
    try: return Decimal(str(v))
    except (InvalidOperation,ValueError,TypeError): return None

def main():
    print('QQQM READ-ONLY PREFLIGHT | NO ORDERS',flush=True)
    checks={}
    bal=call('balance',['balance','--format','json'])
    cash=call('cash',['cash','--format','json'])
    pending=call('open-orders',['open-orders','--format','json'])
    fills=call('today fills',['order-fills-today','--side','all','--exchange','NASDAQ','--code','QQQM','--format','json'])
    for key,result in [('balance',bal),('cash',cash),('open_orders',pending),('today_fills',fills)]:
        checks[key+'_api_ok']=bool(result['data'] and result['data'].get('return_code')==0)
    rows=(bal['data'] or {}).get('result_list') or []
    qqqm=[r for r in rows if r.get('stk_cd')=='QQQM']
    checks['qqqm_initial_share_matches']=len(qqqm)==1 and d(qqqm[0].get('qty'))==1 and d(qqqm[0].get('frgn_stk_book_uv'))==Decimal('276.73')
    others=[r.get('stk_cd') for r in rows if r.get('stk_cd')!='QQQM']
    checks['cash_available_reported']=None
    if cash['data'] and cash['data'].get('return_code')==0:
        usd=[r for r in cash['data'].get('result_list',[]) if r.get('crnc_code')=='USD']
        if len(usd)==1:
            checks['cash_available_reported']=str(usd[0].get('fc_ord_alowa'))
            checks['cash_consistent']=d(usd[0].get('fc_entra'))==d(usd[0].get('fc_pymn_alowa'))==d(usd[0].get('fc_ord_alowa')) and d(usd[0].get('fc_ord_alowa')) is not None
    if pending['data'] and pending['data'].get('return_code')==0:
        checks['no_open_orders_reported']=len(pending['data'].get('result_list') or [])==0
    elif pending['exit_code'] != 0 and '571758' in pending['raw_error'] and '미체결내역이 없습니다' in pending['raw_error']:
        checks['no_open_orders_reported']=True
        checks['open_orders_api_ok']=True
        checks['open_orders_note']='Broker reports no open orders (571758); valid empty-result response, not a transport failure'
    else:
        checks['no_open_orders_reported']=False
        checks['open_orders_note']='Unrecognized open-orders API failure; stop and review'
    if fills['data'] and fills['data'].get('return_code')==0:
        checks['no_qqqm_fills_today']=len(fills['data'].get('result_list') or [])==0
    else: checks['no_qqqm_fills_today']=False
    checks['other_holdings_protected_by_this_script']=True  # Read-only: this script cannot sell any symbol
    checks['settled_cash_independently_verified']=False
    checks['broker_loc_cutoff_verified']=False
    checks['live_order_ack_and_recovery_integrated']=False
    checks['live_orders_enabled']=False
    report={'timestamp_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'status':'READ_ONLY_PREFLIGHT', 'checks':checks,'other_symbols_detected':others,'errors':{k:v['raw_error'] for k,v in [('balance',bal),('cash',cash),('open_orders',pending),('today_fills',fills)] if v['raw_error']},'broker_orders_sent':0,'safe_to_enable_live_orders':False}
    print(json.dumps(report,ensure_ascii=False,indent=2))
    print('PREFLIGHT_FINISHED_NO_ORDERS')
if __name__=='__main__':main()
