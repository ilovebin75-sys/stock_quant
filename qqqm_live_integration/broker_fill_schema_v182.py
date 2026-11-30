#!/usr/bin/env python3
"""V182: offline validation of a real-format historical Kiwoom fill snapshot.
No CLI, network, order transport, or production SQLite access.
"""
import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from cumulative_replay_v160 import replay, ReplayBlocked

HIST='000042873'
EXPECTED_PRICE=Decimal('276.73')

class BrokerFillBlocked(ValueError):
    pass

def integer(v, field):
    try:
        x=Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        raise BrokerFillBlocked(field+'_INVALID')
    if not x.is_finite() or x<0 or x!=x.to_integral_value():
        raise BrokerFillBlocked(field+'_INVALID')
    return int(x)

def audit(payload):
    if not isinstance(payload,dict) or str(payload.get('return_code'))!='0':
        raise BrokerFillBlocked('BROKER_RESPONSE_NOT_SUCCESS')
    rows=payload.get('result_list')
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise BrokerFillBlocked('HISTORICAL_ROW_NOT_UNIQUE')
    r=rows[0]
    if r.get('ord_no')!=HIST or r.get('stk_cd')!='QQQM' or r.get('slby_tp_nm')!='매수':
        raise BrokerFillBlocked('HISTORICAL_ORDER_IDENTITY_MISMATCH')
    if r.get('comm_ord_tp_nm')!='REST API':
        raise BrokerFillBlocked('ORDER_CHANNEL_MISMATCH')
    qty=integer(r.get('ord_qty'),'ORDER_QTY')
    filled=integer(r.get('cntr_qty'),'FILLED_QTY')
    remain=integer(r.get('ord_remnq'),'REMAINING_QTY')
    canceled=integer(r.get('cncl_qty'),'CANCELLED_QTY')
    if (qty,filled,remain,canceled)!=(1,1,0,0):
        raise BrokerFillBlocked('INITIAL_QUANTITY_MISMATCH')
    if filled+remain+canceled!=qty or r.get('ord_stat_nm')!='체결완료':
        raise BrokerFillBlocked('QUANTITY_STATUS_CONFLICT')
    try:
        price=Decimal(str(r.get('cntr_uv')))
    except (InvalidOperation,ValueError,TypeError):
        raise BrokerFillBlocked('PRICE_INVALID')
    if not price.is_finite() or price!=EXPECTED_PRICE:
        raise BrokerFillBlocked('INITIAL_PRICE_MISMATCH')
    try:
        sim=replay([r],1,order_no=HIST)
    except ReplayBlocked as exc:
        raise BrokerFillBlocked('CUMULATIVE_REPLAY_BLOCKED:'+str(exc))
    if sim['checkpoint_filled_qty']!=1 or Decimal(sim['checkpoint_notional_usd'])!=EXPECTED_PRICE:
        raise BrokerFillBlocked('REPLAY_MISMATCH')
    return {'status':'V182_HISTORICAL_BROKER_FILL_SCHEMA_READ_ONLY_VERIFIED',
            'historical_order_no':HIST,'symbol':'QQQM',
            'initial_shares_verified':1,'initial_basis_usd':'276.73',
            'quantity_conservation_verified':True,
            'cumulative_snapshot_replay_verified':True,
            'execution_level_fill_ids_present':False,
            'broker_execution_ids_authenticated':False,
            'real_partial_fills_verified':False,'broker_ack_authenticated':False,
            'broker_transport_connected':False,'broker_orders_sent':0,
            'real_journal_written':False,'real_checkpoint_written':False,
            'live_orders_enabled':False,'safe_to_enable_live_orders':False,
            'next_required':'Authenticated new-order ACK and execution-level fills; settled cash, fresh executable quote, LOC cutoff'}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--audit-v182',action='store_true',required=True)
    ap.add_argument('--input',required=True,help='Path to locally saved redacted JSON response')
    args=ap.parse_args()
    try:
        result=audit(json.loads(Path(args.input).read_text(encoding='utf-8')))
    except (BrokerFillBlocked,ValueError,OSError) as exc:
        print(json.dumps({'status':'V182_BLOCKED','reason':str(exc),'safe_to_enable_live_orders':False},ensure_ascii=False,indent=2))
        raise SystemExit(1)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
