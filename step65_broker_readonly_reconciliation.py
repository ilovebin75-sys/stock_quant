#!/usr/bin/env python3
"""STEP65: fail-closed, redacted, read-only Kiwoom account reconnaissance.
No order APIs, no modifications, no order approval.
"""
import argparse, json, subprocess, shutil, hashlib
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

SYMS=('TSLA','NVDA','QQQ')
OUT=Path('step23_kiwoom_results/step65_broker_readonly_reconciliation_redacted.json')

def call(cli, parts):
    cmd=[cli,'overseas','accounts',*parts]
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=35,check=False)
    except (OSError,subprocess.TimeoutExpired) as e:
        return {'status':'COMMAND_ERROR','error_type':type(e).__name__}
    try:
        data=json.loads(p.stdout)
    except (ValueError,TypeError):
        data=None
    if p.returncode!=0:
        # Do not print raw stdout/stderr; may contain account information.
        return {'status':'NONZERO_UNVERIFIED','exit_code':p.returncode,'json_parsed':data is not None}
    if not isinstance(data,dict):
        return {'status':'SCHEMA_UNVERIFIED','exit_code':p.returncode}
    code=data.get('return_code')
    if code is not None and str(code)!='0':
        return {'status':'API_ERROR_UNVERIFIED','return_code':str(code)[:24]}
    rows=data.get('result_list')
    if not isinstance(rows,list):
        return {'status':'SUCCESS_SCHEMA_UNVERIFIED','top_level_field_names':sorted(k for k in data if k not in ('return_msg',))[:65]}
    return {'status':'SUCCESS','row_count':len(rows),'row_field_names':sorted(set().union(*(set(x) for x in rows if isinstance(x,dict))))[:65],
            'target_exact_match_counts':{s:sum(isinstance(x,dict) and str(x.get('stk_cd','')).upper()==s for x in rows) for s in SYMS}}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('check',choices=['check'])
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    ap.add_argument('--cli',default='kiwoomcli')
    args=ap.parse_args()
    if not args.confirm_real_read:
        ap.error('Read-only real account access requires --confirm-real-read')
    if not shutil.which(args.cli):
        ap.error('kiwoomcli not found')
    now=datetime.now(ZoneInfo('America/New_York'))
    completed=(now.date()-timedelta(days=1))
    # For 2026-11-03 strategy start, never claim historical coverage from one date.
    date_str=completed.strftime('%Y%m%d')
    prefix=['--profile',args.profile,'--format','json']
    checks={}
    checks['balance_all_pages']=call(args.cli,['balance','--pages','0',*prefix])
    for s in SYMS:
        checks['balance_'+s]=call(args.cli,['balance','--exchange','NASDAQ','--code',s,'--pages','0',*prefix])
    checks['open_orders_all_pages']=call(args.cli,['open-orders','--pages','0',*prefix])
    checks['fills_last_completed_ny_date']=call(args.cli,['order-fills-daily','--date',date_str,'--order','order-desc','--side','all','--pages','0',*prefix])
    checks['cash']=call(args.cli,['cash',*prefix])
    report={
      'step':'65','status':'BLOCKED_READ_ONLY_RECONNAISSANCE',
      'checked_at_ny':now.isoformat(),'last_completed_calendar_ny_date_checked':date_str,
      'note':'Calendar date is not guaranteed to be a trading day or fully posted. No historical coverage assumed.',
      'checks':checks,
      'holdings_baseline_reconciled':'NOT_VERIFIED',
      'historical_fills_reconciled':'NOT_VERIFIED',
      'open_orders_verified_for_execution':'NOT_VERIFIED',
      'cash_verified_for_execution':'NOT_VERIFIED',
      'quote_freshness':'NOT_VERIFIED',
      'broker_duplicate_order_protection':'NOT_VERIFIED',
      'execution_approved':False,'broker_orders_sent':False,
    }
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('STEP65: BLOCKED (READ-ONLY BROKER RECONNAISSANCE)')
    print('Checked at NY:',now.isoformat())
    print('Last completed NY calendar date checked:',date_str)
    for name,result in checks.items():
        print(f'{name}: {result["status"]}; rows={result.get("row_count","?")}; target_matches={result.get("target_exact_match_counts","?")}')
    print('Historical holdings/fills reconciliation: NOT VERIFIED')
    print('Status:',OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__':
    main()
