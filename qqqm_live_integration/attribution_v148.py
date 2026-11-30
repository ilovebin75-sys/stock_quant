"""Read-only integrity/ownership audit for durable QQQM intents.

Does not authenticate ACKs or approve trading. Any nonempty journal is
reported as requiring independent broker-order verification.
"""
import sqlite3
from pathlib import Path
from datetime import datetime
from decimal import Decimal, InvalidOperation

class AttributionBlocked(Exception): pass

SLOTS={'A':'BUY','B':'BUY','TP':'SELL','CYCLE_END':'SELL'}
STATES={'RESERVED','ACKED','UNKNOWN','PARTIAL','FILLED','CANCELLED','REJECTED','RECONCILED'}
REQUIRED={'intent_key','strategy_id','symbol','trading_day','slot','side','qty','state',
          'broker_order_no','filled_qty','created_utc','updated_utc'}

def audit(path, broker_orders):
    path=Path(path)
    if not path.is_file():
        raise AttributionBlocked('JOURNAL_NOT_INITIALIZED')
    try:
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5) as db:
            db.execute('PRAGMA query_only=ON')
            cols={r[1] for r in db.execute('PRAGMA table_info(intents)')}
            if not REQUIRED.issubset(cols):
                raise AttributionBlocked('JOURNAL_COLUMNS_MISSING')
            integrity=db.execute('PRAGMA integrity_check').fetchone()
            if not integrity or integrity[0]!='ok':
                raise AttributionBlocked('JOURNAL_INTEGRITY_FAILED')
            rows=db.execute('SELECT intent_key,strategy_id,symbol,trading_day,slot,side,qty,state,broker_order_no,filled_qty,created_utc,updated_utc FROM intents').fetchall()
    except sqlite3.Error as exc:
        raise AttributionBlocked('JOURNAL_READ_FAILED') from exc
    if not isinstance(broker_orders,list):
        raise AttributionBlocked('BROKER_ORDERS_INVALID')
    broker={}
    for row in broker_orders:
        if not isinstance(row,dict) or str(row.get('stk_cd','')).strip()!='QQQM':
            raise AttributionBlocked('BROKER_ROW_INVALID')
        k=(str(row.get('ord_dt','')).strip(),str(row.get('ord_no','')).strip())
        if not k[1] or len(k[0])!=8 or not k[0].isdigit() or k in broker:
            raise AttributionBlocked('BROKER_ORDER_ID_INVALID_OR_DUPLICATE')
        broker[k]=row
    seen_broker=set()
    matched=0
    for key,strategy,symbol,day,slot,side,qty,state,number,filled,created,updated in rows:
        if (strategy!='qqqm_ab_01' or symbol!='QQQM' or slot not in SLOTS or
            side!=SLOTS[slot] or key!=f'qqqm_ab_01:{day}:{slot}' or
            not isinstance(day,str) or len(day)!=8 or not day.isdigit()):
            raise AttributionBlocked('INTENT_IDENTITY_INVALID')
        try: datetime.strptime(day,'%Y%m%d')
        except ValueError as exc: raise AttributionBlocked('INTENT_DATE_INVALID') from exc
        if (type(qty) is not int or qty<=0 or type(filled) is not int or
            filled<0 or filled>qty or state not in STATES):
            raise AttributionBlocked('INTENT_QUANTITY_OR_STATE_INVALID')
        for ts in (created,updated):
            try: datetime.fromisoformat(ts)
            except (ValueError,TypeError): raise AttributionBlocked('INTENT_TIMESTAMP_INVALID')
        if number is not None:
            number=str(number).strip()
            if not number or (day,number) in seen_broker:
                raise AttributionBlocked('BROKER_ACK_ID_MISSING_OR_REUSED')
            seen_broker.add((day,number))
            b=broker.get((day,number))
            if b is None:
                raise AttributionBlocked('JOURNAL_ACK_NOT_FOUND_IN_BROKER_HISTORY')
            if str(b.get('slby_tp_nm','')).strip()!=('매수' if side=='BUY' else '매도'):
                raise AttributionBlocked('JOURNAL_BROKER_SIDE_MISMATCH')
            try:
                bqty=Decimal(str(b.get('ord_qty')))
                bfilled=Decimal(str(b.get('cntr_qty')))
            except (InvalidOperation,TypeError):
                raise AttributionBlocked('BROKER_QTY_INVALID')
            if (not bqty.is_finite() or bqty!=qty or not bfilled.is_finite() or
                bfilled<0 or bfilled>qty or bfilled!=filled):
                raise AttributionBlocked('BROKER_JOURNAL_FILL_MISMATCH')
            matched+=1
        elif state in ('ACKED','PARTIAL','FILLED','RECONCILED') or filled!=0:
            raise AttributionBlocked('ACK_OR_FILL_WITHOUT_ORDER_NUMBER')
    initial=('20261105','000042873')
    if initial not in broker:
        raise AttributionBlocked('INITIAL_ORDER_MISSING')
    if initial in seen_broker:
        raise AttributionBlocked('INITIAL_ORDER_MUST_NOT_BE_REATTRIBUTED')
    unknown=set(broker)-seen_broker-{initial}
    if unknown:
        raise AttributionBlocked('UNATTRIBUTED_BROKER_ORDERS')
    return {'status':'INITIAL_ORDER_AND_EMPTY_INTENTS_VERIFIED' if not rows else 'INTENTS_PRESENT_LIVE_BLOCKED',
            'journal_integrity_verified':True,'intent_count':len(rows),
            'broker_order_count':len(broker),'matched_intent_orders':matched,
            'unattributed_broker_orders':0,'ack_authenticated':False,
            'live_order_eligible':False}
