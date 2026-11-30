#!/usr/bin/env python3
"""V181 isolated durable cumulative-fill replay. No broker access or production writes."""
import argparse
import json
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path
from cumulative_replay_v160 import replay, ReplayBlocked

class RecoveryBlocked(ValueError): pass

def row(q, avg, order='SIM_V181_001', side='매수'):
    return {'ord_no':order,'stk_cd':'QQQM','slby_tp_nm':side,'cntr_qty':str(q),'cntr_uv':str(avg)}

def initialize(db):
    with sqlite3.connect(db) as con:
        con.execute('''CREATE TABLE IF NOT EXISTS fill_checkpoint (order_no TEXT PRIMARY KEY, side TEXT NOT NULL, order_qty INTEGER NOT NULL, filled INTEGER NOT NULL, notional TEXT NOT NULL, state TEXT NOT NULL)''')

def apply(db, order_no, side, qty, snapshots):
    """Atomically commit a candidate cumulative snapshot to isolated checkpoint."""
    con=sqlite3.connect(db,timeout=10,isolation_level=None)
    try:
        con.execute('PRAGMA synchronous=FULL')
        con.execute('BEGIN IMMEDIATE')
        previous=con.execute('SELECT side,order_qty,filled,notional,state FROM fill_checkpoint WHERE order_no=?',(order_no,)).fetchone()
        if previous and (previous[0],previous[1]) != (side,qty): raise RecoveryBlocked('ORDER_IDENTITY_CHANGED')
        filled=previous[2] if previous else 0
        notional=previous[3] if previous else '0'
        result=replay(snapshots,qty,order_no=order_no,side=side,prior_filled=filled,prior_notional=notional)
        new_filled=result['checkpoint_filled_qty']
        state='FILLED' if new_filled==qty else ('PARTIAL' if new_filled else 'UNKNOWN')
        if previous:
            con.execute('UPDATE fill_checkpoint SET filled=?,notional=?,state=? WHERE order_no=?',(new_filled,result['checkpoint_notional_usd'],state,order_no))
        else:
            con.execute('INSERT INTO fill_checkpoint VALUES (?,?,?,?,?,?)',(order_no,side,qty,new_filled,result['checkpoint_notional_usd'],state))
        con.execute('COMMIT')
        return {'state':state,'filled_qty':new_filled,'remaining_qty':qty-new_filled,'new_delta_qty':sum(d['delta_qty'] for d in result['new_deltas'])}
    except Exception:
        if con.in_transaction: con.execute('ROLLBACK')
        raise
    finally: con.close()

def run():
    with tempfile.TemporaryDirectory(prefix='qqqm_v181_isolated_') as temp:
        db=Path(temp)/'checkpoint.sqlite3'
        initialize(db)
        first=apply(db,'SIM_V181_001','BUY',2,[row(1,'276.73')])
        assert first=={'state':'PARTIAL','filled_qty':1,'remaining_qty':1,'new_delta_qty':1}
        repeated=apply(db,'SIM_V181_001','BUY',2,[row(1,'276.73')])
        assert repeated['new_delta_qty']==0 and repeated['state']=='PARTIAL'
        # Each apply reopens the SQLite database, simulating process restart.
        second=apply(db,'SIM_V181_001','BUY',2,[row(2,'277.00')])
        assert second=={'state':'FILLED','filled_qty':2,'remaining_qty':0,'new_delta_qty':1}
        duplicate=apply(db,'SIM_V181_001','BUY',2,[row(2,'277.00')])
        assert duplicate['new_delta_qty']==0
        rejected={}
        for name, snapshots, quantity in [
            ('decreasing_quantity',[row(1,'276.73')],2),
            ('overfill',[row(3,'277.00')],2),
            ('conflicting_average',[row(2,'278.00')],2),
            ('wrong_order',[row(2,'277.00',order='WRONG')],2),
            ('wrong_symbol',[dict(row(2,'277.00'),stk_cd='TSLA')],2)]:
            try: apply(db,'SIM_V181_001','BUY',quantity,snapshots)
            except ReplayBlocked: rejected[name]=True
            else: raise AssertionError(name+' NOT BLOCKED')
        try: apply(db,'SIM_V181_001','SELL',2,[row(2,'277.00',side='매도')])
        except RecoveryBlocked: rejected['identity_change']=True
        else: raise AssertionError('IDENTITY CHANGE NOT BLOCKED')
        with sqlite3.connect(db) as con:
            saved=con.execute('SELECT filled,notional,state FROM fill_checkpoint WHERE order_no=?',('SIM_V181_001',)).fetchone()
        assert saved[0]==2 and Decimal(saved[1])==Decimal('554.00') and saved[2]=='FILLED'
        return {'status':'V181_ISOLATED_PARTIAL_FILL_RESTART_VERIFIED','partial_fill_state_verified':True,
                'restart_incremental_fill_verified':True,'duplicate_cumulative_snapshot_noop':True,
                'invalid_snapshots_blocked':rejected,'atomic_isolated_checkpoint_verified':True,
                'broker_execution_ids_authenticated':False,'broker_ack_authenticated':False,
                'real_partial_fills_verified':False,'real_journal_written':False,
                'real_checkpoint_written':False,'broker_transport_connected':False,
                'broker_orders_sent':0,'live_orders_enabled':False,'safe_to_enable_live_orders':False,
                'next_required':'Authenticated ACK and execution-level fill IDs, settled cash, fresh executable quote, LOC cutoff'}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--rehearse-partial-restart-v181',action='store_true',required=True)
    parser.parse_args()
    print(json.dumps(run(),ensure_ascii=False,indent=2))
