#!/usr/bin/env python3
"""Offline cross-API historical order reconciliation; never sends broker orders."""
import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

class ReconcileBlocked(ValueError): pass

def dec(value, key):
    try: v = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError): raise ReconcileBlocked(key+'_INVALID')
    if not v.is_finite() or v < 0: raise ReconcileBlocked(key+'_INVALID')
    return v

def one(payload, key):
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        raise ReconcileBlocked(key+'_API_FAILURE')
    rows = payload.get('result_list')
    if not isinstance(rows, list): raise ReconcileBlocked(key+'_ROWS_INVALID')
    matches = [r for r in rows if isinstance(r,dict) and r.get('ord_no') == '000042873']
    if len(matches) != 1: raise ReconcileBlocked(key+'_ORDER_NOT_UNIQUE')
    return matches[0]

def audit(order_payload, fill_payload):
    o, f = one(order_payload,'ORDERS'), one(fill_payload,'FILLS')
    required = ('ord_no','stk_cd','crnc_code','slby_tp_nm','ord_qty','cntr_qty','cncl_qty','ord_remnq','cntr_uv','ord_uv','ord_time','comm_ord_tp_nm')
    for k in required:
        if k in ('ord_qty','cntr_qty','cncl_qty','ord_remnq','cntr_uv','ord_uv'):
            if dec(o.get(k),k) != dec(f.get(k),k): raise ReconcileBlocked(k+'_CROSS_API_MISMATCH')
        elif o.get(k) != f.get(k): raise ReconcileBlocked(k+'_CROSS_API_MISMATCH')
    if o.get('ord_dt') != '20261105': raise ReconcileBlocked('ORDER_DATE_MISMATCH')
    if (o.get('stk_cd'),o.get('crnc_code'),o.get('slby_tp_nm'),o.get('comm_ord_tp_nm')) != ('QQQM','USD','매수','REST API'):
        raise ReconcileBlocked('IDENTITY_MISMATCH')
    if o.get('trde_tp') != '시장가' or f.get('frgn_trde_tp') != '시장가': raise ReconcileBlocked('ORDER_TYPE_MISMATCH')
    if f.get('ord_stat_nm') != '체결완료': raise ReconcileBlocked('FILL_STATUS_MISMATCH')
    if tuple(dec(o[k],k) for k in ('ord_qty','cntr_qty','cncl_qty','ord_remnq')) != (1,1,0,0):
        raise ReconcileBlocked('QUANTITY_MISMATCH')
    if dec(o['cntr_uv'],'cntr_uv') != Decimal('276.73') or dec(o.get('cntr_amt'),'cntr_amt') != Decimal('276.73'):
        raise ReconcileBlocked('COST_BASIS_MISMATCH')
    return {'status':'V192_HISTORICAL_CROSS_API_RECONCILED', 'historical_order_no':'000042873',
            'initial_strategy_shares':1,'initial_basis_usd':'276.73',
            'order_api':'ust21180','fill_api':'ust21150','cross_api_consistent':True,
            'historical_order_fully_filled':True,'execution_level_fill_ids_authenticated':False,
            'new_order_ack_authenticated':False,'broker_loc_cutoff_authenticated':False,
            'broker_orders_sent':0,'real_journal_written':False,'real_checkpoint_written':False,
            'live_orders_enabled':False,'safe_to_enable_live_orders':False}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--orders-json',required=True)
    p.add_argument('--fills-json',required=True)
    a=p.parse_args()
    try:
        result=audit(json.loads(Path(a.orders_json).read_text()),json.loads(Path(a.fills_json).read_text()))
    except (ReconcileBlocked, OSError, ValueError) as e:
        print(json.dumps({'status':'V192_BLOCKED','reason':str(e),'safe_to_enable_live_orders':False},indent=2)); raise SystemExit(1)
    print(json.dumps(result,indent=2))

if __name__=='__main__': main()
