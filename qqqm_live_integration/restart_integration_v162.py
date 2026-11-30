"""V162 fail-closed read-only cross-check of journal, broker history, and durable checkpoint.

No checkpoint bootstrap or writes. Missing checkpoint is explicitly unverified.
Synthetic tests may initialize separate temporary databases, never real accounts.
"""
import sqlite3
from pathlib import Path
from decimal import Decimal, InvalidOperation
from durable_checkpoint_v161 import read_checkpoint, CheckpointBlocked

class IntegrationBlocked(ValueError): pass

def _uint(value, label):
    try: n=Decimal(str(value))
    except (InvalidOperation,ValueError,TypeError): raise IntegrationBlocked(label+'_INVALID')
    if not n.is_finite() or n<0 or n!=n.to_integral_value(): raise IntegrationBlocked(label+'_INVALID')
    return int(n)

def _money(value,label):
    try: n=Decimal(str(value))
    except (InvalidOperation,ValueError,TypeError): raise IntegrationBlocked(label+'_INVALID')
    if not n.is_finite() or n<0: raise IntegrationBlocked(label+'_INVALID')
    return n

def audit(journal_path, checkpoint_path, broker_orders, *, initial_order_no='000042873'):
    """Never authorizes orders. Full verification requires authenticated ACK and execution provenance elsewhere."""
    if not isinstance(broker_orders,list): raise IntegrationBlocked('BROKER_HISTORY_NOT_LIST')
    if not Path(journal_path).is_file(): raise IntegrationBlocked('JOURNAL_MISSING')
    try:
        with sqlite3.connect(Path(journal_path).resolve().as_uri()+'?mode=ro',uri=True) as con:
            con.row_factory=sqlite3.Row
            intents=[dict(r) for r in con.execute('SELECT * FROM intents')]
    except sqlite3.Error as exc: raise IntegrationBlocked('JOURNAL_READ_FAILED') from exc
    orders={}
    for r in broker_orders:
        if not isinstance(r,dict) or str(r.get('stk_cd','')).upper()!='QQQM': raise IntegrationBlocked('BROKER_ROW_INVALID')
        key=(str(r.get('ord_dt','')),str(r.get('ord_no','')))
        if len(key[0])!=8 or not key[0].isdigit() or not key[1] or key in orders: raise IntegrationBlocked('BROKER_ID_INVALID_OR_DUPLICATE')
        orders[key]=r
    initial=('20261105',initial_order_no)
    if initial not in orders: raise IntegrationBlocked('INITIAL_ORDER_MISSING')
    if _uint(orders[initial].get('cntr_qty'),'INITIAL_FILL')!=1 or _money(orders[initial].get('cntr_uv'),'INITIAL_PRICE')!=Decimal('276.73'):
        raise IntegrationBlocked('INITIAL_FILL_MISMATCH')
    issues=[]; seen=set(); matched=0; checkpoint_verified=0
    for intent in intents:
        if intent.get('strategy_id')!='qqqm_ab_01' or intent.get('symbol')!='QQQM': raise IntegrationBlocked('INTENT_OWNERSHIP_INVALID')
        qty=_uint(intent.get('qty'),'INTENT_QTY'); filled=_uint(intent.get('filled_qty'),'INTENT_FILLED')
        if not qty or filled>qty: raise IntegrationBlocked('INTENT_QUANTITY_INVALID')
        order_no=str(intent.get('broker_order_no') or '').strip()
        key=(str(intent.get('trading_day')),order_no)
        if not order_no or key not in orders:
            issues.append('UNMATCHED_INTENT:'+str(intent.get('intent_key'))); continue
        if key==initial or key in seen: raise IntegrationBlocked('DUPLICATE_OR_INITIAL_ATTRIBUTION')
        seen.add(key); matched+=1
        broker=orders[key]
        bqty=_uint(broker.get('ord_qty'),'BROKER_ORDER_QTY')
        bfilled=_uint(broker.get('cntr_qty'),'BROKER_FILLED_QTY')
        if bqty!=qty or bfilled!=filled: issues.append('JOURNAL_BROKER_QTY_MISMATCH:'+order_no)
        if str(intent.get('state')) in ('RESERVED','UNKNOWN','ACKED','PARTIAL'):
            issues.append('UNRESOLVED_INTENT:'+order_no)
        if not checkpoint_path:
            issues.append('CHECKPOINT_PATH_NOT_CONFIGURED:'+order_no); continue
        try: cp=read_checkpoint(checkpoint_path,order_no)
        except CheckpointBlocked:
            issues.append('CHECKPOINT_MISSING_OR_INVALID:'+order_no); continue
        side=str(intent.get('side','')).upper()
        if (cp['symbol']!='QQQM' or cp['side']!=side or cp['order_qty']!=qty or
            cp['filled_qty']!=bfilled or _money(cp['notional_usd'],'CHECKPOINT_NOTIONAL')!=
            Decimal(bfilled)*_money(broker.get('cntr_uv'),'BROKER_AVERAGE')):
            issues.append('CHECKPOINT_BROKER_MISMATCH:'+order_no)
        else: checkpoint_verified+=1
    unattributed=[k for k in orders if k!=initial and k not in seen]
    if unattributed: issues.append('UNATTRIBUTED_BROKER_ORDERS')
    return {'status':'V162_READ_ONLY_RESTART_INTEGRATION_AUDIT',
            'initial_order_verified':True,'journal_intent_count':len(intents),
            'matched_intent_order_count':matched,'checkpoint_matched_order_count':checkpoint_verified,
            'unattributed_broker_order_count':len(unattributed),
            'issue_count':len(issues),'issues':issues,
            'real_restart_recovery_verified':False,'broker_ack_authenticated':False,
            'real_partial_fill_verified':False,'checkpoint_database_written_by_live_check':False,
            'safe_to_enable_live_orders':False,'auto_retry_unknown_allowed':False,'broker_orders_sent':0}
