"""Fail-closed read-only broker/journal reconciliation; no order transport."""
import sqlite3
from pathlib import Path
from decimal import Decimal, InvalidOperation

class RecoveryBlocked(Exception): pass

def _qty(v, field):
    try: n=Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError): raise RecoveryBlocked(field+'_INVALID')
    if not n.is_finite() or n<0 or n!=n.to_integral_value(): raise RecoveryBlocked(field+'_INVALID')
    return int(n)

def reconcile(journal_path, broker_orders, *, historical_order='000042873'):
    """Read-only reconciliation. No unknown orders or intents can be silently cleared.

    This intentionally blocks any new order intent until authenticated ACK/fill
    accounting and broker-side ownership attribution are implemented.
    """
    path=Path(journal_path)
    if not path.is_file(): raise RecoveryBlocked('JOURNAL_NOT_INITIALIZED')
    try:
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5) as con:
            con.execute('PRAGMA query_only=ON')
            rows=con.execute('SELECT intent_key,trading_day,slot,side,qty,state,broker_order_no,filled_qty FROM intents').fetchall()
    except sqlite3.Error as e: raise RecoveryBlocked('JOURNAL_SCHEMA_OR_READ_FAILURE') from e
    if not isinstance(broker_orders,list): raise RecoveryBlocked('BROKER_HISTORY_INVALID')
    orders={}
    for r in broker_orders:
        if not isinstance(r,dict) or str(r.get('stk_cd','')).strip().upper()!='QQQM':
            raise RecoveryBlocked('BROKER_HISTORY_UNFILTERED')
        order_no=str(r.get('ord_no','')).strip()
        date=str(r.get('ord_dt','')).strip()
        if not order_no or len(date)!=8 or not date.isdigit(): raise RecoveryBlocked('BROKER_ORDER_ID_INVALID')
        key=(date,order_no)
        if key in orders: raise RecoveryBlocked('BROKER_ORDER_DUPLICATED')
        _qty(r.get('ord_qty'),'BROKER_ORDER_QTY')
        filled=_qty(r.get('cntr_qty'),'BROKER_FILLED_QTY')
        if filled>_qty(r.get('ord_qty'),'BROKER_ORDER_QTY'): raise RecoveryBlocked('BROKER_OVERFILL')
        orders[key]=r
    known=[r for (date,num),r in orders.items() if num==historical_order and date=='20261105']
    if len(known)!=1: raise RecoveryBlocked('INITIAL_ORDER_NOT_FOUND')
    initial=known[0]
    if (_qty(initial.get('cntr_qty'),'INITIAL_FILL')!=1 or
        Decimal(str(initial.get('cntr_uv','-1')))!=Decimal('276.73') or
        str(initial.get('slby_tp_nm','')).strip()!='매수'):
        raise RecoveryBlocked('INITIAL_FILL_MISMATCH')
    if len(orders)!=1: raise RecoveryBlocked('UNATTRIBUTED_BROKER_ORDERS')
    # V144 journal is a reservation-only store. ACK/fill ownership has not
    # been proven in production, so ANY intent must block live eligibility.
    if rows:
        return {'status':'JOURNAL_INTENTS_REQUIRE_AUTHENTICATED_RECOVERY',
                'intent_count':len(rows),'broker_qqqm_orders':len(orders),
                'recovery_verified':False,'live_order_eligible':False}
    return {'status':'INITIAL_HISTORY_AND_EMPTY_JOURNAL_MATCHED',
            'intent_count':0,'broker_qqqm_orders':1,
            'initial_order_no':historical_order,
            'recovery_verified':True,'live_order_eligible':False}
