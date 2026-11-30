#!/usr/bin/env python3
"""STEP75: read-only order preview. NEVER sends orders."""
import argparse, datetime, json, os, subprocess, sys
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

SYMS = ('TSLA','NVDA','QQQ')
TARGET = {'TSLA':Decimal('0.257'),'NVDA':Decimal('0.293'),'QQQ':Decimal('0.450')}
BUDGET = Decimal('3000')
OUT = 'step23_kiwoom_results/step75_approval_order_preview_redacted.json'

def cli(args):
    cmd = ['kiwoomcli'] + args + ['--profile', PROFILE, '--format','json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
        if p.returncode != 0:
            s=(p.stderr+' '+p.stdout)
            if '571758' in s and ('미체결내역이 없습니다' in s or '체결내역이 없습니다' in s):
                return {'_no_data': True}
            raise ValueError('nonzero CLI response (details withheld)')
        d=json.loads(p.stdout)
        if d.get('return_code') != 0: raise ValueError('API return_code not zero')
        return d
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError) as e:
        raise RuntimeError(f'{args[2] if len(args)>2 else args[1]}: {type(e).__name__}: {e}')

def num(v):
    return Decimal(str(v).strip().lstrip('+'))

def main():
    ap=argparse.ArgumentParser(description='Read-only STEP75 order preview; NEVER submits orders')
    ap.add_argument('action',choices=['check'])
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    a=ap.parse_args()
    if not a.confirm_real_read: ap.error('--confirm-real-read required for live account READS')
    global PROFILE
    PROFILE=a.profile
    ny=datetime.datetime.now(ZoneInfo('America/New_York'))
    problems=[]
    if ny.weekday()>=5 or not (datetime.time(9,35)<=ny.time()<datetime.time(16,0)):
        problems.append('NOT_REGULAR_SESSION_WINDOW')
    balances=cli(['overseas','accounts','balance','--pages','0'])
    rows=balances.get('result_list')
    if not isinstance(rows,list): problems.append('BALANCE_SCHEMA_UNKNOWN');rows=[]
    held={s:0 for s in SYMS}
    other=[]
    for r in rows:
        s=str(r.get('stk_cd','')).strip().upper()
        if s in held: held[s]+=int(r.get('qty','0'))
        elif s: other.append(s)
    if any(held.values()):problems.append('TARGET_HOLDINGS_NONZERO_REPLAN_REQUIRED')
    cash=cli(['overseas','accounts','cash'])
    usd=[r for r in cash.get('result_list',[]) if r.get('crnc_code')=='USD']
    if len(usd)!=1:problems.append('USD_CASH_SCHEMA_UNKNOWN');available=Decimal('0')
    else: available=num(usd[0].get('fc_ord_alowa','0'))
    if available < BUDGET: problems.append('CASH_BELOW_STRATEGY_BUDGET')
    open_orders=cli(['overseas','accounts','open-orders','--pages','0'])
    if not open_orders.get('_no_data'):
        problems.append('OPEN_ORDERS_NOT_CONFIRMED_EMPTY')
    fills=cli(['overseas','accounts','order-fills-daily','--date',ny.strftime('%Y%m%d'),'--order','order-desc','--side','all','--pages','0'])
    if not fills.get('_no_data'):
        problems.append('TODAY_FILLS_NOT_CONFIRMED_EMPTY')
    asks={};quote_age={}
    for s in SYMS:
        d=cli(['overseas','orderbooks','list','--exchange','NASDAQ','--code',s])
        if d.get('stk_cd')!=s or d.get('stex_tp')!='ND':
            problems.append('QUOTE_ID_MISMATCH_'+s);continue
        try:
            asks[s]=num(d['sel_1bid'])
            t=datetime.datetime.strptime(d['dt']+d['bid_tm'],'%Y%m%d%H:%M').replace(tzinfo=ZoneInfo('America/New_York'))
            age=(ny-t).total_seconds()
            quote_age[s]=round(age)
            if not (-30<=age<=90):problems.append('STALE_QUOTE_'+s)
            if asks[s]<=0:problems.append('INVALID_ASK_'+s)
        except (ValueError,KeyError):problems.append('QUOTE_SCHEMA_UNKNOWN_'+s)
    # Historical candidate only: not an optimization result.
    qty={'TSLA':1,'NVDA':3,'QQQ':1}
    costs={s:(asks[s]*qty[s]) for s in asks}
    total=sum(costs.values(),Decimal('0'))
    if len(asks)!=3:problems.append('MISSING_QUOTE')
    if total > BUDGET:problems.append('BUDGET_EXCEEDED_BEFORE_FEES')
    # Fail closed: no verified actual fees, no durable duplicate lock, no historical reconciliation or approval.
    problems += ['ACTUAL_FEES_NOT_VERIFIED','DURABLE_DUPLICATE_GUARD_NOT_VERIFIED','HISTORICAL_RECONCILIATION_NOT_VERIFIED','EXPLICIT_ORDER_APPROVAL_MISSING']
    result={'step':75,'status':'BLOCKED_NO_ORDERS_SENT','checked_ny':ny.isoformat(),
            'strategy':'TARGET_WEIGHT_FIRST (historical quantity candidate only; not reoptimized)',
            'budget_usd':str(BUDGET),'available_usd':str(available),'holdings':held,
            'other_symbols':other,'quotes_ask_usd':{s:str(v) for s,v in asks.items()},
            'quote_age_seconds':quote_age,'candidate_quantity':qty,
            'candidate_cost_usd':{s:str(v) for s,v in costs.items()},
            'candidate_total_before_fees_usd':str(total),
            'remaining_budget_before_fees_usd':str(BUDGET-total),
            'blocked_reasons':problems,'orders_sent':0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print('STEP75: BLOCKED (READ-ONLY ORDER PREVIEW)')
    print('NY checked:',ny.isoformat())
    print('USD orderable:',available,'| target holdings:',held,'| other:',other)
    for s in SYMS:print(s,'ask:',asks.get(s),'age_seconds:',quote_age.get(s),'candidate_qty:',qty[s])
    print('Candidate total before fees:',total)
    print('BLOCKED REASONS:',', '.join(problems))
    print('Status:',OUT)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')

if __name__=='__main__':
    try:main()
    except Exception as e:
        print('STEP75: BLOCKED (READ FAILURE):',str(e),file=sys.stderr)
        sys.exit(2)
