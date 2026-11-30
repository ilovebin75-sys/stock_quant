#!/usr/bin/env python3
"""V177 offline broker snapshot reconciliation. NEVER sends orders or writes production DB."""
import argparse, json
from decimal import Decimal, InvalidOperation
from pathlib import Path

ORDER_NO='000042873'
FIELDS=('ord_no','stk_cd','ord_qty','cntr_qty','ord_remnq')

def number(x):
    if isinstance(x,bool) or x is None: raise ValueError('MISSING_NUMBER')
    try: n=Decimal(str(x))
    except (InvalidOperation,ValueError): raise ValueError('BAD_NUMBER')
    if not n.is_finite() or n<0: raise ValueError('INVALID_NUMBER')
    return n

def parse_response(value, kind):
    if not isinstance(value,dict): raise ValueError(kind+'_NOT_OBJECT')
    if kind=='open_orders' and value.get('error_code')==571758 and '571758' in str(value.get('error_message','')) and '미체결내역이 없습니다' in str(value.get('error_message','')):
        return []
    if value.get('return_code')!=0 or not isinstance(value.get('result_list'),list): raise ValueError(kind+'_API_ERROR_OR_MISSING_ROWS')
    return value['result_list']

def reconcile(payload):
    result={'status':'V177_OFFLINE_BROKER_RECONCILIATION_BLOCKED','blocking_reasons':[],
            'order_identity_verified':False,'order_fill_totals_verified':False,
            'historical_initial_position_verified':False,'open_orders_absent_verified':False,
            'today_empty_is_not_historical_proof':True,'execution_level_fill_ids_verified':False,
            'broker_ack_authenticated':False,'broker_transport_connected':False,
            'real_journal_written':False,'real_checkpoint_written':False,'broker_orders_sent':0,
            'live_orders_enabled':False,'safe_to_enable_live_orders':False}
    try:
        orders=parse_response(payload['orders_by_period'],'orders_by_period')
        fills=parse_response(payload['order_fills_daily'],'order_fills_daily')
        today=parse_response(payload['order_fills_today'],'order_fills_today')
        opens=parse_response(payload['open_orders'],'open_orders')
        def pick(rows,kind):
            matches=[r for r in rows if isinstance(r,dict) and r.get('ord_no')==ORDER_NO]
            if len(matches)!=1: raise ValueError(kind+'_EXPECTED_ONE_INITIAL_ORDER')
            return matches[0]
        o=pick(orders,'ORDERS'); f=pick(fills,'FILLS')
        for r in (o,f):
            if any(k not in r for k in FIELDS): raise ValueError('REQUIRED_FIELD_MISSING')
            if r['stk_cd']!='QQQM' or r.get('slby_tp_nm')!='매수': raise ValueError('ORDER_IDENTITY_MISMATCH')
            if number(r['ord_qty'])!=1 or number(r['cntr_qty'])!=1 or number(r['ord_remnq'])!=0: raise ValueError('INITIAL_ORDER_QTY_MISMATCH')
            if number(r.get('cncl_qty',0))!=0 or number(r.get('mdfy_qty',0))!=0: raise ValueError('INITIAL_ORDER_CHANGED')
            if number(r.get('cntr_uv'))!=Decimal('276.73'): raise ValueError('INITIAL_FILL_PRICE_MISMATCH')
        if o.get('ord_dt')!='20261105' or f.get('ord_stat_nm')!='체결완료': raise ValueError('ORDER_DATE_OR_STATUS_MISMATCH')
        if number(o.get('cntr_amt'))!=Decimal('276.73'): raise ValueError('INITIAL_FILL_AMOUNT_MISMATCH')
        result['order_identity_verified']=True
        result['order_fill_totals_verified']=True
        result['historical_initial_position_verified']=True
        # Empty today does not prove historical status; any unexpected same-order row is blocked.
        if any(not isinstance(r,dict) for r in today): raise ValueError('TODAY_ROW_MALFORMED')
        if any(r.get('ord_no')==ORDER_NO for r in today): raise ValueError('HISTORICAL_ORDER_UNEXPECTEDLY_IN_TODAY')
        if opens: raise ValueError('OPEN_ORDERS_PRESENT_REQUIRE_MANUAL_RECONCILIATION')
        result['open_orders_absent_verified']=True
        result['status']='V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED'
    except (KeyError,TypeError,ValueError) as e:
        result['blocking_reasons'].append(str(e))
    result['next_required']='Live read-only broker reconciliation and authenticated new-order ACK; execution-level partial fills, settled cash, executable quote, LOC cutoff'
    return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--reconcile-offline-v177',action='store_true',required=True)
    ap.add_argument('--fixture',type=Path,default=Path(__file__).with_name('fixtures_v177')/'historical_qqqm.json')
    args=ap.parse_args()
    try: output=reconcile(json.loads(args.fixture.read_text()))
    except (OSError,ValueError) as e:
        output={'status':'V177_OFFLINE_BROKER_RECONCILIATION_BLOCKED','blocking_reasons':[str(e)],'live_orders_enabled':False,'broker_orders_sent':0,'safe_to_enable_live_orders':False}
    print(json.dumps(output,ensure_ascii=False,indent=2))
    if output['status']!='V177_OFFLINE_HISTORICAL_RECONCILIATION_VERIFIED':raise SystemExit(2)
if __name__=='__main__':main()
