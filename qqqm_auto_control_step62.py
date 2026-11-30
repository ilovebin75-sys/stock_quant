#!/usr/bin/env python3
"""STEP61: persistent QQQM stop switch. No broker API calls, no orders.

STOP/EMERGENCY record a durable prohibition. EMERGENCY does NOT cancel orders:
use Kiwoom app to cancel any existing broker orders. RESUME only requests a
future safety review; it NEVER enables trading. Future order transport MUST
call assert_order_allowed() immediately before every order submission, and
again under the same shared interprocess lock used by the submitter.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT=Path('qqqm_state')
STATE=ROOT/'qqqm_control.json'
LOCK=ROOT/'qqqm_control.lock'
LEDGER=ROOT/'cycle_ledger.sqlite3'
MODES={'STOPPED','EMERGENCY_STOP','REVIEW_REQUIRED'}

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

@contextmanager
def locked():
    ROOT.mkdir(parents=True,exist_ok=True)
    with LOCK.open('a+') as handle:
        fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(handle.fileno(),fcntl.LOCK_UN)

def read_state():
    if not STATE.exists():
        return {'mode':'STOPPED','reason':'Default fail-closed: no prior control state','updated_utc':None}
    try:
        data=json.loads(STATE.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or data.get('mode') not in MODES:
            raise ValueError('unknown mode')
        return data
    except (OSError,ValueError,TypeError):
        return {'mode':'EMERGENCY_STOP','reason':'Invalid/unreadable control state: fail-closed','updated_utc':None}

def save_state(mode,reason):
    data={'version':1,'symbol':'QQQM','profile':'quant_bin','mode':mode,
          'reason':reason,'updated_utc':now(),'broker_cancel_verified':False}
    fd,name=tempfile.mkstemp(prefix='.qqqm_control_',dir=ROOT)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(name,STATE)
        dir_fd=os.open(ROOT,os.O_RDONLY)
        try: os.fsync(dir_fd)
        finally: os.close(dir_fd)
    finally:
        if os.path.exists(name): os.unlink(name)
    return data

def ledger_summary():
    if not LEDGER.is_file(): return 'MISSING (BLOCKED)'
    try:
        con=sqlite3.connect(f'file:{LEDGER.resolve()}?mode=ro',uri=True,timeout=5)
        try:
            m=dict(con.execute('SELECT key,value FROM meta'))
        finally: con.close()
        return f"execution={m.get('execution','UNKNOWN')} | reconciliation={m.get('pending_reconciliation','UNKNOWN')} | cycle_day={m.get('cycle_day','UNKNOWN')}"
    except (sqlite3.Error,OSError): return 'UNREADABLE (BLOCKED)'

def assert_order_allowed():
    """Future execution integration: ALWAYS fails until independently approved.

    Holding the lock across final check AND order submission is mandatory;
    this function alone is not sufficient to prevent a stop/order race.
    """
    state=read_state()
    raise RuntimeError(f"ORDER BLOCKED: control={state['mode']}; live execution not implemented/approved")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('stop','emergency-stop','status','resume'))
    p.add_argument('--reason',default='User requested')
    a=p.parse_args()
    with locked():
        if a.action=='stop':
            prior=read_state()
            if prior['mode']=='EMERGENCY_STOP':
                s=prior
                print('EMERGENCY STOP PRESERVED | ordinary STOP cannot downgrade emergency state')
            else:
                s=save_state('STOPPED',a.reason)
                print('STOP RECORDED | NEW AUTOMATED ORDERS MUST BE BLOCKED')
        elif a.action=='emergency-stop':
            s=save_state('EMERGENCY_STOP',a.reason)
            print('EMERGENCY STOP RECORDED | NEW AUTOMATED ORDERS MUST BE BLOCKED')
            print('WARNING: EXISTING BROKER ORDERS NOT CANCELED. CHECK/CANCEL IN KIWOOM APP NOW.')
        elif a.action=='resume':
            s=read_state()
            if s['mode']=='EMERGENCY_STOP':
                print('BLOCKED: emergency stop remains; manually verify/cancel broker orders first')
                return
            s=save_state('REVIEW_REQUIRED','Resume requested; requires fresh broker checks and separate explicit live approval')
            print('RESUME REQUESTED ONLY | NO TRADING ENABLED')
        else:
            s=read_state()
        print('CONTROL:',s['mode'],'| UPDATED:',s.get('updated_utc') or 'NEVER')
        print('LEDGER:',ledger_summary())
        print('ZERO BROKER CALLS | ZERO ORDERS | ZERO LEDGER WRITES')
        print('IMPORTANT: Future trading engine must enforce this switch; current engine has no order transport.')

if __name__=='__main__': main()
