#!/usr/bin/env python3
"""STEP89: refresh broker READ-ONLY checks and generate expiring NON-EXECUTABLE order ticket.
Never sends orders, never requests live order approval. Requires STEP88 in cwd.
"""
import argparse, hashlib, json, subprocess, sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

BASE=Path('step23_kiwoom_results')
SRC=BASE/'step88_integrated_preflight_redacted.json'
DST=BASE/'step89_unapproved_order_ticket.json'
SYMS=('TSLA','NVDA','QQQ')

def main():
    p=argparse.ArgumentParser(description='Read-only fresh ticket, never orders')
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--confirm-real-read', action='store_true')
    args=p.parse_args()
    if not args.confirm_real_read: p.error('Read-only account access requires --confirm-real-read')
    script=Path('step88_integrated_live_preflight.py')
    if not script.is_file(): p.error('Place step88_integrated_live_preflight.py in this directory first')
    run=subprocess.run([sys.executable,str(script),'check','--profile',args.profile,'--confirm-real-read'],capture_output=True,text=True,timeout=240)
    if run.returncode: print('STEP88 READ FAILED; no ticket:',run.stderr[-500:]); sys.exit(2)
    try:
        r=json.loads(SRC.read_text(encoding='utf-8'))
        if r.get('step')!=88 or r.get('orders_sent')!=0 or r.get('approval_granted') is not False:
            raise ValueError('UNEXPECTED_SOURCE_STATUS')
        c=r['candidate']; q=c['qty']; quotes=r['quotes']
        if set(q)!=set(SYMS) or any(not quotes[s]['fresh'] for s in SYMS):
            raise ValueError('MISSING_OR_STALE_QUOTES')
        if any(not isinstance(q[s],int) or q[s]<0 for s in SYMS): raise ValueError('INVALID_QUANTITIES')
        if Decimal(c['estimated_total_usd'])>Decimal('3000') or Decimal(c['estimated_total_usd'])>Decimal(r['usd_orderable']):
            raise ValueError('BUDGET_EXCEEDED')
        ny=datetime.now(ZoneInfo('America/New_York'))
        checked=datetime.fromisoformat(r['ny_checked'])
        if not 0 <= (ny-checked).total_seconds() <= 120: raise ValueError('SOURCE_TOO_OLD')
        orders=[{'symbol':s,'side':'BUY','quantity':q[s], 'limit_usd':quotes[s]['ask'],
                 'gross_usd':c['per_symbol_gross_usd'][s]} for s in SYMS if q[s]>0]
        ticket={'step':89,'mode':'UNAPPROVED_READ_ONLY_TICKET','created_ny':ny.isoformat(),
                'expires_ny':(ny+timedelta(seconds=90)).isoformat(),
                'orders':orders,'gross_usd':c['gross_usd'],
                'fee_estimate_usd_user_attested_only':c['estimated_fee_usd'],
                'total_estimate_usd':c['estimated_total_usd'],
                'remaining_budget_usd':c['remaining_budget_usd'],
                'unresolved_gates':[k for k,v in r['gates'].items() if not v],
                'approval_granted':False,'execution_enabled':False,'orders_sent':0,
                'notice':'NOT A BROKER ORDER. DO NOT REUSE LIMITS AFTER EXPIRY.'}
        canonical=json.dumps(ticket,sort_keys=True,separators=(',',':'))
        ticket['ticket_sha256']=hashlib.sha256(canonical.encode()).hexdigest()
        DST.parent.mkdir(parents=True,exist_ok=True)
        DST.write_text(json.dumps(ticket,ensure_ascii=False,indent=2),encoding='utf-8')
        print('STEP89: UNAPPROVED ORDER TICKET — EXECUTION BLOCKED')
        for o in orders: print(f"  {o['symbol']} BUY {o['quantity']} @ ${o['limit_usd']} (REFERENCE ONLY)")
        print('Total estimate:',ticket['total_estimate_usd'],'USD')
        print('UNRESOLVED:',', '.join(ticket['unresolved_gates']))
        print('Ticket:',DST)
        print('NO ORDER SENT. NO APPROVAL GIVEN. DO NOT RUN --confirm BROKER COMMANDS.')
    except (KeyError,TypeError,ValueError,ArithmeticError) as e:
        print('STEP89 BLOCKED:',str(e)); sys.exit(3)

if __name__=='__main__': main()
