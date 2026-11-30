"""V158 read-only journal-to-broker reconciliation diagnostics. Never authorizes orders.

No assumptions about unverified execution-level schemas are made. Unknown,
partial, duplicated or unaccounted orders fail closed.
"""
import sqlite3
from pathlib import Path
from decimal import Decimal, InvalidOperation

class RecoveryBlocked(Exception):
    pass

def _integer(value, label):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise RecoveryBlocked(label + '_INVALID')
    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise RecoveryBlocked(label + '_INVALID')
    return int(d)

def audit(journal_path, broker_orders, initial_order_no='000042873'):
    """Compare persisted intents with broker orders, conservatively and read-only."""
    journal_path = Path(journal_path)
    if not journal_path.is_file():
        raise RecoveryBlocked('JOURNAL_NOT_INITIALIZED')
    with sqlite3.connect(journal_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'intents' not in tables:
            raise RecoveryBlocked('INTENTS_TABLE_MISSING')
        cols = {r[1] for r in con.execute('PRAGMA table_info(intents)')}
        required = {'intent_key','strategy_id','symbol','trading_day','slot','side','qty','state','broker_order_no','filled_qty'}
        if not required <= cols:
            raise RecoveryBlocked('INTENTS_SCHEMA_UNVERIFIED')
        con.row_factory = sqlite3.Row
        intents = [dict(r) for r in con.execute('SELECT * FROM intents ORDER BY intent_key')]
    if not isinstance(broker_orders, list):
        raise RecoveryBlocked('BROKER_HISTORY_NOT_LIST')
    indexed = {}
    for order in broker_orders:
        if not isinstance(order, dict) or str(order.get('stk_cd','')).strip().upper() != 'QQQM':
            raise RecoveryBlocked('BROKER_ORDER_ROW_UNVERIFIED')
        number = str(order.get('ord_no','')).strip()
        date = str(order.get('ord_dt','')).strip()
        if not number or len(date) != 8 or not date.isdigit():
            raise RecoveryBlocked('BROKER_ORDER_ID_OR_DATE_MISSING')
        key = (date,number)
        if key in indexed:
            raise RecoveryBlocked('DUPLICATE_BROKER_ORDER')
        indexed[key] = order
    initial = [(k,r) for k,r in indexed.items() if k == ('20261105',initial_order_no)]
    if len(initial) != 1:
        raise RecoveryBlocked('INITIAL_ORDER_NOT_FOUND')
    attributed = set()
    unresolved = []
    for intent in intents:
        if intent['strategy_id'] != 'qqqm_ab_01' or intent['symbol'] != 'QQQM':
            raise RecoveryBlocked('INTENT_OWNERSHIP_INVALID')
        if intent['state'] not in ('RESERVED','ACKED','UNKNOWN','PARTIAL','FILLED','CANCELLED','REJECTED','RECONCILED'):
            raise RecoveryBlocked('INTENT_STATE_INVALID')
        qty = _integer(intent['qty'], 'INTENT_QTY')
        filled = _integer(intent['filled_qty'], 'INTENT_FILLED_QTY')
        if qty < 1 or filled > qty:
            raise RecoveryBlocked('INTENT_QTY_INVALID')
        order_no = str(intent['broker_order_no'] or '').strip()
        if order_no:
            key = (str(intent['trading_day']),order_no)
            if key in attributed:
                raise RecoveryBlocked('DUPLICATE_BROKER_ATTRIBUTION')
            if key not in indexed:
                unresolved.append('BROKER_ORDER_MISSING:' + intent['intent_key'])
            else:
                order = indexed[key]
                broker_filled = _integer(order.get('cntr_qty'), 'BROKER_FILLED_QTY')
                broker_qty = _integer(order.get('ord_qty'), 'BROKER_ORDER_QTY')
                if broker_qty != qty or broker_filled != filled:
                    unresolved.append('FILL_QUANTITY_MISMATCH:' + intent['intent_key'])
                attributed.add(key)
        else:
            unresolved.append('INTENT_WITHOUT_BROKER_ORDER:' + intent['intent_key'])
        if intent['state'] in ('RESERVED','ACKED','UNKNOWN','PARTIAL'):
            unresolved.append('UNRESOLVED_INTENT:' + intent['intent_key'])
    extra = [k for k in indexed if k != ('20261105',initial_order_no) and k not in attributed]
    if extra:
        unresolved.append('UNATTRIBUTED_BROKER_ORDERS')
    return {
        'status': 'V158_READ_ONLY_JOURNAL_BROKER_AUDIT',
        'intent_count': len(intents),
        'broker_order_count': len(indexed),
        'matched_intent_order_count': len(attributed),
        'unattributed_broker_order_count': len(extra),
        'unresolved_issue_count': len(unresolved),
        'issues': unresolved,
        'initial_order_verified': True,
        'execution_level_partial_fills_verified': False,
        'journal_attribution_ready_for_future_orders': False,
        'safe_to_enable_live_orders': False,
        'auto_retry_unknown_allowed': False,
        'broker_orders_sent': 0,
    }
