#!/usr/bin/env python3
"""STEP74: read-only preflight for approval-based Kiwoom overseas equity trading.
No order endpoint is called. No --confirm flag is accepted or generated.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

SYMS = ('TSLA','NVDA','QQQ')
TARGET = {'TSLA':0.257,'NVDA':0.293,'QQQ':0.45}
BASE = ['kiwoomcli','overseas']
NO_OPEN = '해당 계좌의미체결내역이 없습니다'
NO_FILLS = '해당 계좌의 체결내역이 없습니다'


def call(parts, profile):
    cmd = BASE + parts + ['--profile',profile,'--format','json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
    except Exception as e:
        return {'status':'ERROR','detail':type(e).__name__}
    raw = (p.stdout or '') + '\n' + (p.stderr or '')
    if p.returncode != 0:
        if parts[1] == 'open-orders' and NO_OPEN in raw:
            return {'status':'NO_DATA_ENDPOINT_REPORTED'}
        if parts[1] == 'order-fills-daily' and NO_FILLS in raw:
            return {'status':'NO_DATA_ENDPOINT_REPORTED'}
        return {'status':'ERROR','exit_code':p.returncode,'detail':'CLI_NONZERO'}
    try:
        data = json.loads(p.stdout)
    except Exception:
        return {'status':'ERROR','detail':'INVALID_JSON'}
    if not isinstance(data,dict) or str(data.get('return_code','')) != '0':
        return {'status':'ERROR','detail':'API_UNVERIFIED'}
    return {'status':'SUCCESS','data':data}


def num(x):
    try: return float(str(x).replace(',','').strip())
    except (TypeError,ValueError): return None


def main():
    ap=argparse.ArgumentParser(description='STEP74 READ-ONLY approval preflight')
    ap.add_argument('action',choices=['check'])
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    ap.add_argument('--max-quote-age-seconds',type=int,default=120)
    a=ap.parse_args()
    if not a.confirm_real_read:
        ap.error('Read-only broker access requires --confirm-real-read')
    ny=dt.datetime.now(ZoneInfo('America/New_York'))
    result={'step':74,'checked_at_ny':ny.isoformat(),'mode':'READ_ONLY',
            'order_transmission':'DISABLED','approval':'NOT_GRANTED',
            'budget_usd':3000,'strategy':'TARGET_WEIGHT_FIRST',
            'targets':TARGET,'checks':{},'quote_summary':{},'gates':{}}
    checks=result['checks']
    checks['balance']=call(['accounts','balance','--pages','0'],a.profile)
    checks['cash']=call(['accounts','cash'],a.profile)
    checks['open_orders']=call(['accounts','open-orders','--pages','0'],a.profile)
    checks['fills_today']=call(['accounts','order-fills-daily','--date',ny.strftime('%Y%m%d'),'--order','order-desc','--side','all','--pages','0'],a.profile)
    for s in SYMS:
        checks['quote_'+s]=call(['orderbooks','list','--exchange','NASDAQ','--code',s],a.profile)

    b=checks['balance']; c=checks['cash']
    holdings={s:None for s in SYMS}
    other_holdings=[]
    if b['status']=='SUCCESS' and isinstance(b['data'].get('result_list'),list):
        holdings={s:0 for s in SYMS}
        for row in b['data']['result_list']:
            sym=str(row.get('stk_cd','')).upper().strip()
            q=num(row.get('qty'))
            if sym in holdings:
                holdings[sym]=int(q) if q is not None and q.is_integer() else None
            else:
                other_holdings.append(sym)
    result['target_holdings']=holdings
    result['other_holdings_symbols']=other_holdings
    usd=None
    if c['status']=='SUCCESS' and isinstance(c['data'].get('result_list'),list):
        for row in c['data']['result_list']:
            if row.get('crnc_code')=='USD':
                usd=num(row.get('fc_ord_alowa'))
    result['usd_orderable']=usd
    result['gates']['balance_scope']=all(v is not None for v in holdings.values())
    result['gates']['budget_cash']=usd is not None and usd >= 3000
    result['gates']['open_orders_no_data']=checks['open_orders']['status']=='NO_DATA_ENDPOINT_REPORTED' or (checks['open_orders']['status']=='SUCCESS' and checks['open_orders']['data'].get('result_list')==[])
    result['gates']['fills_today_no_data']=checks['fills_today']['status']=='NO_DATA_ENDPOINT_REPORTED' or (checks['fills_today']['status']=='SUCCESS' and checks['fills_today']['data'].get('result_list')==[])
    for s in SYMS:
        q=checks['quote_'+s]
        sm={'status':q['status'],'ask':None,'bid':None,'quote_ny':None,'age_seconds':None,'fresh':False}
        if q['status']=='SUCCESS':
            d=q['data']; ask=num(d.get('sel_1bid')); bid=num(d.get('buy_1bid'))
            sm['ask']=ask; sm['bid']=bid
            try:
                stamp=dt.datetime.strptime(str(d.get('dt',''))+' '+str(d.get('bid_tm','')),'%Y%m%d %H:%M').replace(tzinfo=ZoneInfo('America/New_York'))
                age=(ny-stamp).total_seconds()
                sm['quote_ny']=stamp.isoformat(); sm['age_seconds']=round(age)
                # bid_tm minute resolution; do not assume quote is current within a minute
                sm['fresh']=(0 <= age <= a.max_quote_age_seconds and ask is not None and bid is not None and ask>0 and bid>0 and ask>=bid and d.get('stk_cd')==s and d.get('stex_tp')=='ND')
            except (ValueError,TypeError):
                pass
        result['quote_summary'][s]=sm
    result['gates']['all_quotes_recent']=all(result['quote_summary'][s]['fresh'] for s in SYMS)
    result['gates']['regular_session']=(ny.weekday()<5 and dt.time(9,35)<=ny.time()<dt.time(16,0))
    result['gates']['actual_fees_confirmed']=False
    result['gates']['durable_duplicate_guard']=False
    result['gates']['explicit_order_approval']=False
    result['gates']['historical_reconciliation']=False
    result['status']='BLOCKED'
    out=Path('step23_kiwoom_results/step74_approval_preflight_redacted.json')
    out.parent.mkdir(parents=True,exist_ok=True)
    # strip raw API payloads to avoid exposing account details
    safe={k:v for k,v in result.items() if k!='checks'}
    safe['checks']={k:{key:val for key,val in v.items() if key!='data'} for k,v in checks.items()}
    out.write_text(json.dumps(safe,ensure_ascii=False,indent=2),encoding='utf-8')
    print('STEP74: BLOCKED (READ-ONLY APPROVAL PREFLIGHT)')
    print('NY checked:',ny.isoformat())
    print('Holdings TSLA/NVDA/QQQ:',holdings,'| other symbols:',other_holdings)
    print('USD orderable:',usd,'| strategy budget: $3000')
    for s in SYMS:
        x=result['quote_summary'][s]
        print(f'{s}: ask={x["ask"]} bid={x["bid"]} age_seconds={x["age_seconds"]} fresh={x["fresh"]}')
    for k,v in result['gates'].items(): print('GATE',k,':', 'PASS' if v else 'BLOCKED')
    print('Status:',out)
    print('NO ORDERS SENT. No order approval granted.')

if __name__=='__main__': main()
