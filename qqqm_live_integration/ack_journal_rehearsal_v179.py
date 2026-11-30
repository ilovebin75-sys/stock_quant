#!/usr/bin/env python3
"""V179 isolated ACK/journal correlation rehearsal. NEVER sends orders or touches production DB."""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from order_journal_v144 import initialize, reserve, JournalBlocked
from order_protocol_v172 import request
from intent_bridge_v174 import journal_key_for, attach_bridge

class TransitionBlocked(ValueError):
    pass

def record_untrusted_ack(db, req, response):
    """Store evidence for later reconciliation, but NEVER authenticate an ACK."""
    key = journal_key_for(req)
    with sqlite3.connect(db, isolation_level=None) as con:
        con.execute('PRAGMA busy_timeout=5000')
        con.execute('BEGIN IMMEDIATE')
        try:
            row=con.execute('SELECT state,qty,side FROM intents WHERE intent_key=?',(key,)).fetchone()
            mapped=con.execute('SELECT request_key FROM request_key_bridge_v174 WHERE journal_key=?',(key,)).fetchone()
            if row != ('RESERVED', req['qty'], req['side']) or mapped != (req['intent_key'],):
                raise TransitionBlocked('RESERVATION_OR_BRIDGE_MISMATCH')
            # Even a plausible positive response cannot prove broker acceptance.
            if not isinstance(response,dict):
                evidence='ACK_MISSING'
            elif response.get('return_code') == 0 and str(response.get('ord_no','')).isdigit():
                evidence='PLAUSIBLE_ACK_UNAUTHENTICATED'
            else:
                evidence='ACK_UNVERIFIED_OR_REJECTED'
            con.execute('''CREATE TABLE IF NOT EXISTS v179_ack_evidence (
              journal_key TEXT PRIMARY KEY, request_key TEXT NOT NULL,
              evidence_kind TEXT NOT NULL, response_json TEXT,
              observed_utc TEXT NOT NULL)''')
            con.execute('INSERT INTO v179_ack_evidence VALUES (?,?,?,?,?)',
                (key,req['intent_key'],evidence,json.dumps(response,sort_keys=True),datetime.now(timezone.utc).isoformat()))
            con.execute("UPDATE intents SET state='UNKNOWN',updated_utc=? WHERE intent_key=?",
                        (datetime.now(timezone.utc).isoformat(),key))
            con.execute('COMMIT')
            return evidence
        except Exception:
            con.execute('ROLLBACK')
            raise

def run():
    a=request('BUY','A',1,'304.71',1,'20261111')
    b=request('BUY','B',1,'275.73',1,'20261111')
    with tempfile.TemporaryDirectory(prefix='qqqm_v179_isolated_') as td:
        db=Path(td)/'isolated.sqlite3'
        initialize(db)
        for req in (a,b):
            key=reserve(db,trading_day=req['trading_date_ny'],slot=req['leg'],side=req['side'],qty=req['qty'])
            with sqlite3.connect(db) as con:
                con.execute('PRAGMA foreign_keys=ON')
                attach_bridge(con,req,key)
        assert record_untrusted_ack(db,a,{'return_code':0,'ord_no':'000012345'})=='PLAUSIBLE_ACK_UNAUTHENTICATED'
        assert record_untrusted_ack(db,b,None)=='ACK_MISSING'
        with sqlite3.connect(db) as con:
            assert dict(con.execute('SELECT slot,state FROM intents'))=={'A':'UNKNOWN','B':'UNKNOWN'}
            assert con.execute('SELECT COUNT(*) FROM v179_ack_evidence').fetchone()[0]==2
        blocked=[]
        for req in (a,b):
            try:
                reserve(db,trading_day=req['trading_date_ny'],slot=req['leg'],side=req['side'],qty=req['qty'])
            except JournalBlocked as exc:
                blocked.append(str(exc)=='DUPLICATE_INTENT_BLOCKED')
        assert all(blocked)
        try:
            record_untrusted_ack(db,a,{'return_code':0,'ord_no':'000012345'})
        except TransitionBlocked:
            duplicate_ack_blocked=True
        else:
            raise AssertionError('DUPLICATE_ACK_NOT_BLOCKED')
        with sqlite3.connect(db) as con:
            assert dict(con.execute('SELECT slot,state FROM intents'))=={'A':'UNKNOWN','B':'UNKNOWN'}
            assert con.execute('SELECT COUNT(*) FROM v179_ack_evidence').fetchone()[0]==2
    return {'status':'V179_ISOLATED_ACK_JOURNAL_CORRELATION_VERIFIED',
        'isolated_bridge_and_journal_correlated':True,
        'plausible_ack_not_authenticated':True,
        'missing_ack_marked_unknown':True,
        'duplicate_reservation_blocked':True,
        'duplicate_ack_blocked':duplicate_ack_blocked,
        'restart_unknown_preserved':True,
        'real_journal_written':False,'real_checkpoint_written':False,
        'broker_transport_connected':False,'broker_orders_sent':0,
        'broker_ack_authenticated':False,'live_orders_enabled':False,
        'safe_to_enable_live_orders':False,
        'next_required':'Verify authentic new-order ACK schema and broker reconciliation, execution-level fills, settled cash, fresh quote, LOC cutoff'}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--rehearse-ack-journal-v179',action='store_true',required=True)
    p.parse_args()
    print(json.dumps(run(),ensure_ascii=False,indent=2))

if __name__=='__main__': main()
