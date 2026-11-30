#!/usr/bin/env python3
"""STEP44: read-only balance response scope diagnostic; never places orders."""
import argparse
import json
import re
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('step23_kiwoom_results')
CONFIG = ROOT / 'step40_strategy_config.json'
REPORT = ROOT / 'step44_balance_scope_redacted.json'
EXPECTED = {'strategy_id':'kiwoom_us_quant_001','profile_alias':'quant_bin',
 'start_date_us_market':'2026-11-03','start_date_timezone':'America/New_York',
 'symbols':['TSLA','NVDA','QQQ'],'budget_usd':'3000.00','buy_only':True,
 'sell_existing_holdings':False,'real_orders_enabled':False}
TARGETS = ('TSLA','NVDA','QQQ')
# Metadata values are never printed: account identifiers or tokens may appear there.
PAGINATION_HINT = re.compile(r'page|next|continu|cursor|offset|total|count|more|has_more|tr_cont|tr_next',re.I)

def main():
    ap=argparse.ArgumentParser(description='Read-only account balance scope audit; no orders')
    ap.add_argument('action',choices=['check'])
    ap.add_argument('--profile',choices=['quant_bin'],default='quant_bin')
    ap.add_argument('--confirm-real-read',action='store_true')
    ap.add_argument('--timeout',type=int,default=25)
    args=ap.parse_args()
    if not args.confirm_real_read:
        ap.error('Read-only broker access requires --confirm-real-read')
    if not 1 <= args.timeout <= 120:
        ap.error('--timeout must be 1..120')
    try:
        config=json.loads(CONFIG.read_text(encoding='utf-8'))
        config_ok=isinstance(config,dict) and all(config.get(k)==v for k,v in EXPECTED.items())
    except (OSError,ValueError):
        config_ok=False
    status='NOT_QUERIED'
    result={'status':'BLOCKED','config':'MATCHED' if config_ok else 'MISSING_OR_MISMATCH',
            'balance_endpoint':'NOT_QUERIED','row_count':None,
            'target_exact_match_counts':{s:0 for s in TARGETS},
            'top_level_metadata_key_hints':[], 'row_field_presence_counts':{},
            'complete_account_balance_verified':False,'starting_holdings_verified':False,
            'zero_holdings_proven':False,'ledger_modified':False,
            'orders_sent':False,'timestamp_utc':datetime.now(timezone.utc).isoformat()}
    if config_ok:
        cli=shutil.which('kiwoomcli')
        if not cli:
            status='CLI_NOT_FOUND'
        else:
            try:
                p=subprocess.run([cli,'overseas','accounts','balance','--profile',args.profile,
                                  '--format','json'],capture_output=True,text=True,
                                 timeout=args.timeout,check=False)
                if p.returncode != 0:
                    status='CLI_NONZERO_EXIT'
                else:
                    try:
                        obj=json.loads(p.stdout)
                    except (ValueError,TypeError):
                        obj=None
                    if not isinstance(obj,dict) or str(obj.get('return_code'))!='0':
                        status='INVALID_OR_UNSUCCESSFUL_RESPONSE'
                    elif not isinstance(obj.get('result_list'),list):
                        status='RESULT_LIST_NOT_LIST'
                    else:
                        status='SUCCESS_SCOPE_UNVERIFIED'
                        rows=obj['result_list']
                        result['row_count']=len(rows)
                        result['top_level_metadata_key_hints']=sorted(k for k in obj if isinstance(k,str) and PAGINATION_HINT.search(k))[:25]
                        counts=Counter()
                        exact=Counter()
                        for row in rows:
                            if not isinstance(row,dict):
                                continue
                            for field in ('stk_cd','qty','poss_qty'):
                                if field in row: counts[field]+=1
                            code=row.get('stk_cd')
                            if isinstance(code,str) and code.strip().upper() in TARGETS:
                                exact[code.strip().upper()]+=1
                        result['row_field_presence_counts']=dict(counts)
                        result['target_exact_match_counts']={s:exact[s] for s in TARGETS}
            except subprocess.TimeoutExpired:
                status='TIMEOUT'
            except OSError:
                status='OS_ERROR'
    result['balance_endpoint']=status
    ROOT.mkdir(parents=True,exist_ok=True)
    REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('STEP44: BLOCKED (BALANCE SCOPE / STARTING HOLDINGS UNVERIFIED)')
    print('strategy_config:',result['config'])
    print('balance_endpoint:',status)
    print('balance_rows:',result['row_count'])
    print('target_exact_matches:',result['target_exact_match_counts'])
    print('pagination_metadata_key_hints:',result['top_level_metadata_key_hints'])
    print('response_completeness: NOT VERIFIED')
    print('starting_holdings: NOT VERIFIED')
    print('strategy_ledger: UNCHANGED')
    print('Status:',REPORT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__':
    main()
