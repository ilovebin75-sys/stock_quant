#!/usr/bin/env python3
"""STEP66: Kiwoom read-only endpoint error classification; never sends orders.
Only emits allowlisted error categories/codes, never raw broker messages.
"""
import argparse, json, re, shutil, subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

OUT=Path('step23_kiwoom_results/step66_readonly_error_diagnostics_redacted.json')
KNOWN={
 'open-orders': '해당 계좌의미체결내역이 없습니다.',
 'order-fills-daily': '해당 계좌의 체결내역이 없습니다.',
}

def probe(cli, profile, endpoint, date):
    args=[cli,'overseas','accounts',endpoint]
    if endpoint=='order-fills-daily':
        args+=['--date',date,'--order','order-desc','--side','all','--pages','0']
    else:
        args+=['--pages','0']
    args+=['--profile',profile,'--format','json']
    try:
        p=subprocess.run(args,capture_output=True,text=True,timeout=40,check=False)
    except (OSError,subprocess.TimeoutExpired) as exc:
        return {'classification':'COMMAND_FAILED','exception_type':type(exc).__name__}
    combined=(p.stdout or '')+'\n'+(p.stderr or '')
    # Extract only the already known public error code; never print raw messages.
    codes=sorted(set(re.findall(r'\[2000\]\((\d{6}):',combined)))
    is_known=(p.returncode!=0 and '[2000](571758:' in combined and KNOWN[endpoint] in combined)
    result={'exit_code':p.returncode,'known_error_code_571758':('571758' in codes),
            'exact_known_no_data_message':is_known,
            'classification':('NO_DATA_ENDPOINT_REPORTED' if is_known else 'UNVERIFIED_NONZERO' if p.returncode!=0 else 'SUCCESS_UNVERIFIED')}
    if p.returncode==0:
        try:
            data=json.loads(p.stdout)
            if isinstance(data,dict):
                result['api_return_code_zero']=str(data.get('return_code'))=='0'
                rows=data.get('result_list')
                result['row_count']=len(rows) if isinstance(rows,list) else None
                result['classification']='SUCCESS_ROWS_REPORTED' if result['api_return_code_zero'] and isinstance(rows,list) else 'SUCCESS_SCHEMA_UNVERIFIED'
        except (ValueError,TypeError):
            result['classification']='SUCCESS_NONJSON_UNVERIFIED'
    return result

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('check',choices=['check'])
    ap.add_argument('--profile',default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    ap.add_argument('--date',help='YYYYMMDD completed NY date; default prior NY calendar date')
    ap.add_argument('--cli',default='kiwoomcli')
    a=ap.parse_args()
    if not a.confirm_real_read: ap.error('Must explicitly confirm read-only broker requests')
    if not shutil.which(a.cli): ap.error('CLI unavailable')
    now=datetime.now(ZoneInfo('America/New_York'))
    date=a.date or (now.date()-timedelta(days=1)).strftime('%Y%m%d')
    if not re.fullmatch(r'20\d{6}',date): ap.error('Date must be YYYYMMDD')
    if date>=now.strftime('%Y%m%d'): ap.error('Date must be before current NY calendar date')
    checks={k:probe(a.cli,a.profile,k,date) for k in KNOWN}
    report={'step':66,'status':'BLOCKED_READ_ONLY_DIAGNOSTICS','checked_at_ny':now.isoformat(),
            'fills_date_checked':date,'checks':checks,
            'limitations':['No-data message applies only to the exact endpoint and queried date/time',
                           'No-data does not establish historical fills coverage or starting holdings',
                           'Current open orders may change immediately after the snapshot',
                           'No raw account payload or broker messages saved'],
            'broker_reconciled':False,'execution_approved':False,'orders_sent':False}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('STEP66: BLOCKED (READ-ONLY ERROR DIAGNOSTICS)')
    print('NY checked:',now.isoformat(),'| fills date:',date)
    for name,res in checks.items():
        print(name+':',res['classification'],'| exit:',res.get('exit_code','?'),'| rows:',res.get('row_count','?'))
    print('Broker reconciliation: NOT VERIFIED')
    print('Status:',OUT)
    print('Execution NOT approved; NO broker orders sent.')
if __name__=='__main__': main()
