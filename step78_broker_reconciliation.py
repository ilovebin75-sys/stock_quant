#!/usr/bin/env python3
"""STEP78: READ-ONLY broker snapshot vs local order guard. NEVER submits orders."""
import argparse, json, sqlite3, subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SYMBOLS={'TSLA','NVDA','QQQ'}
NO_OPEN='해당 계좌의미체결내역이 없습니다'
NO_FILLS='해당 계좌의 체결내역이 없습니다'

def query(parts, profile, empty_marker=None):
    cmd=['kiwoomcli','overseas','accounts',*parts,'--profile',profile,'--format','json']
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=40)
    except (OSError,subprocess.TimeoutExpired) as e:
        return {'state':'ERROR','reason':type(e).__name__}
    raw=(p.stdout or '')+'\n'+(p.stderr or '')
    if p.returncode!=0:
        if empty_marker and empty_marker in raw:
            return {'state':'EMPTY_REPORTED','count':0}
        return {'state':'ERROR','reason':'CLI_NONZERO'}
    try: data=json.loads(p.stdout)
    except (ValueError,TypeError): return {'state':'ERROR','reason':'INVALID_JSON'}
    if not isinstance(data,dict) or str(data.get('return_code'))!='0':
        return {'state':'ERROR','reason':'API_NOT_SUCCESS'}
    rows=data.get('result_list')
    if not isinstance(rows,list): return {'state':'ERROR','reason':'UNEXPECTED_RESULT_LIST'}
    # Do not persist or display raw account/order records.
    return {'state':'EMPTY' if not rows else 'HAS_RECORDS','count':len(rows),
            'symbols_in_response':sorted({str(r.get('stk_cd','')).upper() for r in rows if isinstance(r,dict) and str(r.get('stk_cd','')).upper() in SYMBOLS})}

def local_guard(path):
    if not path.exists(): return {'state':'ERROR','reason':'DB_MISSING'}
    try:
        # read-only mode: no schema changes or writes
        con=sqlite3.connect(f'file:{path.resolve()}?mode=ro',uri=True,timeout=10)
        rows=con.execute('SELECT state,COUNT(*) FROM step77_intents GROUP BY state').fetchall()
        total=sum(n for _,n in rows)
        con.close()
        return {'state':'EMPTY' if total==0 else 'HAS_RECORDS','count':total,'states':dict(rows)}
    except (sqlite3.Error,OSError): return {'state':'ERROR','reason':'DB_READ_FAILED'}

def main():
    ap=argparse.ArgumentParser(description='STEP78 broker reconciliation snapshot; READ ONLY, no orders')
    ap.add_argument('command',choices=['check'])
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--db',default='step23_kiwoom_results/approval_orders.sqlite3')
    ap.add_argument('--confirm-real-read',action='store_true')
    args=ap.parse_args()
    if not args.confirm_real_read: ap.error('Requires --confirm-real-read (read-only permission, NOT order approval)')
    ny=datetime.now(ZoneInfo('America/New_York'))
    day=ny.strftime('%Y%m%d')
    results={
        'holdings':query(['balance','--pages','0'],args.profile),
        'open_orders':query(['open-orders','--pages','0'],args.profile,NO_OPEN),
        'fills_today':query(['order-fills-daily','--date',day,'--order','order-desc','--side','all','--pages','0'],args.profile,NO_FILLS),
        'local_guard':local_guard(Path(args.db))
    }
    # This is a snapshot, not historical reconciliation; even all empty does not prove no older trades.
    open_clear=results['open_orders']['state'] in ('EMPTY','EMPTY_REPORTED')
    fills_clear=results['fills_today']['state'] in ('EMPTY','EMPTY_REPORTED')
    local_clear=results['local_guard']['state']=='EMPTY'
    balance_ok=results['holdings']['state'] in ('EMPTY','HAS_RECORDS')
    gates={'balance_query_valid':balance_ok,'open_orders_snapshot_clear':open_clear,
           'today_fills_snapshot_clear':fills_clear,'local_guard_empty':local_clear,
           'historical_reconciliation_verified':False,'actual_fees_verified':False,
           'broker_linked_duplicate_guard_verified':False,'explicit_order_approval':False}
    out={'step':78,'checked_at_ny':ny.isoformat(),'trade_date_ny':day,'mode':'READ_ONLY',
         'results':results,'gates':gates,'status':'BLOCKED','orders_sent':0,
         'warning':'Empty today is NOT proof of historical reconciliation. Do not submit orders.'}
    target=Path('step23_kiwoom_results/step78_broker_reconciliation_redacted.json')
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
    print('STEP78: BLOCKED (READ-ONLY BROKER RECONCILIATION SNAPSHOT)')
    print('New York:',ny.isoformat())
    for k,v in results.items(): print(k+':',json.dumps(v,ensure_ascii=False))
    for k,v in gates.items(): print('GATE',k,':','PASS' if v else 'BLOCKED')
    print('Status:',target)
    print('NO ORDERS SENT. NO ORDER APPROVAL GRANTED.')

if __name__=='__main__': main()
