#!/usr/bin/env python3
"""STEP34: read-only, privacy-preserving Kiwoom CLI response diagnostics. No order commands."""
import argparse, json, os, re, shutil, subprocess
from pathlib import Path
from datetime import datetime, timezone

OUT=Path('step23_kiwoom_results/step34_response_diagnostics_redacted.json')
COMMANDS=('balance','cash','open-orders','order-fills-today')
SECRET_WORDS=('account','acct','token','secret','password','authorization','appkey','appsecret','key','email','phone','name','계좌','성명','전화','주민','주소')

def safe_key(k):
    s=str(k)
    if any(w in s.lower() for w in SECRET_WORDS): return '[PRIVATE_FIELD]'
    return re.sub(r'\d{5,}','[DIGITS]',s)[:65]

def shape(obj, depth=0):
    if depth>=5:return {'type':type(obj).__name__}
    if isinstance(obj,dict):
        out={}
        for k,v in list(obj.items())[:35]:
            sk=safe_key(k)
            if sk=='[PRIVATE_FIELD]':continue
            if sk in ('return_code','error_code') and isinstance(v,(int,str)):
                out[sk]=str(v)[:20]
            elif sk in ('return_msg','message','error_message','msg'):
                out[sk]='[MESSAGE_REDACTED]'
            else:out[sk]=shape(v,depth+1)
        return {'type':'object','fields':out,'field_count':len(obj)}
    if isinstance(obj,list):return {'type':'array','length':len(obj),'sample_shape':shape(obj[0],depth+1) if obj else None}
    if isinstance(obj,str):return {'type':'string','empty':not bool(obj),'numeric_looking':bool(re.fullmatch(r'-?\d+(\.\d+)?',obj))}
    if isinstance(obj,(int,float)):return {'type':'number'}
    if isinstance(obj,bool):return {'type':'boolean'}
    return {'type':'null'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['check'])
    p.add_argument('--profile',choices=['quant_bin'],default='quant_bin')
    p.add_argument('--confirm-real-read',action='store_true')
    p.add_argument('--timeout',type=int,default=30)
    a=p.parse_args()
    if not a.confirm_real_read:p.error('read-only broker access requires --confirm-real-read')
    if not 5<=a.timeout<=120:p.error('timeout must be 5..120')
    exe=shutil.which('kiwoomcli')
    if not exe:p.error('kiwoomcli not found; export PATH="$HOME/.local/bin:$PATH"')
    result={'step':34,'status':'REVIEW_ONLY','checked_utc':datetime.now(timezone.utc).isoformat(),
            'execution_approved':False,'real_orders_enabled':False,'commands':{},
            'notes':['Only response structure is recorded; values and messages are redacted.',
                     'Nonzero CLI exit or Kiwoom 2000 is NOT interpreted as no open orders.',
                     'Account cash, positions, historical fills, market calendar and quote freshness remain unverified.']}
    for cmd in COMMANDS:
        argv=[exe,'overseas','accounts',cmd,'--profile',a.profile,'--format','json']
        try:
            run=subprocess.run(argv,capture_output=True,text=True,timeout=a.timeout,check=False)
            raw=run.stdout.strip()
            try:
                data=json.loads(raw)
                desc={'cli_exit_code':run.returncode,'stdout_json':True,'response_shape':shape(data)}
            except json.JSONDecodeError:
                desc={'cli_exit_code':run.returncode,'stdout_json':False,
                      'stdout_present':bool(raw),'stderr_present':bool(run.stderr)}
        except subprocess.TimeoutExpired:
            desc={'status':'TIMEOUT'}
        except OSError:
            desc={'status':'CLI_EXECUTION_ERROR'}
        result['commands'][cmd]=desc
    OUT.parent.mkdir(parents=True,exist_ok=True)
    temp=OUT.with_suffix('.tmp')
    with open(temp,'w',encoding='utf-8') as f:json.dump(result,f,indent=2,ensure_ascii=False)
    os.chmod(temp,0o600);os.replace(temp,OUT)
    print('STEP34: REVIEW_ONLY')
    for cmd,desc in result['commands'].items():
        print(f'{cmd}: exit={desc.get("cli_exit_code","N/A")}, JSON={desc.get("stdout_json","N/A")}')
    print('Sanitized response STRUCTURES ONLY:',OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__':main()
