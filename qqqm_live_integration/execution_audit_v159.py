"""Read-only daily-fill schema audit. No orders, writes, or inferred execution IDs."""
from decimal import Decimal, InvalidOperation

class ExecutionAuditBlocked(Exception):
    pass

def quantity(value, name):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ExecutionAuditBlocked(name + '_INVALID')
    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise ExecutionAuditBlocked(name + '_INVALID')
    return int(d)

def audit(payload, historical_orders, initial_order_no='000042873'):
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        raise ExecutionAuditBlocked('DAILY_FILLS_UNVERIFIED_RESPONSE')
    rows = payload.get('result_list')
    if not isinstance(rows, list) or not isinstance(historical_orders, list):
        raise ExecutionAuditBlocked('FILLS_OR_HISTORY_NOT_LIST')
    # Daily API may return cumulative order snapshots, not individual executions.
    initial = [r for r in rows if isinstance(r, dict) and str(r.get('ord_no','')).strip() == initial_order_no]
    if len(initial) != 1:
        raise ExecutionAuditBlocked('INITIAL_DAILY_ORDER_NOT_UNIQUE')
    row = initial[0]
    if str(row.get('stk_cd','')).strip().upper() != 'QQQM' or str(row.get('slby_tp_nm','')).strip() != '매수':
        raise ExecutionAuditBlocked('INITIAL_DAILY_ORDER_IDENTITY_MISMATCH')
    if quantity(row.get('cntr_qty'), 'INITIAL_FILL_QTY') != 1:
        raise ExecutionAuditBlocked('INITIAL_FILL_QTY_MISMATCH')
    try:
        price = Decimal(str(row.get('cntr_uv')))
    except (InvalidOperation, TypeError, ValueError):
        raise ExecutionAuditBlocked('INITIAL_FILL_PRICE_INVALID')
    if not price.is_finite() or price != Decimal('276.73'):
        raise ExecutionAuditBlocked('INITIAL_FILL_PRICE_MISMATCH')
    broker_initial = [r for r in historical_orders if isinstance(r,dict) and str(r.get('ord_no','')).strip() == initial_order_no]
    if len(broker_initial) != 1 or quantity(broker_initial[0].get('cntr_qty'), 'HISTORY_FILLED_QTY') != 1:
        raise ExecutionAuditBlocked('HISTORY_DAILY_FILL_MISMATCH')
    # Do not mistake a cumulative row for an execution record.
    possible_ids = ('cntr_no','exec_no','execution_id','fill_id','cntr_seq')
    verified_unique_execution_ids = False
    return {
        'status':'V159_DAILY_FILL_SCHEMA_AUDIT_READ_ONLY',
        'daily_row_count':len(rows),
        'initial_order_matching_rows':len(initial),
        'initial_daily_vs_period_quantity_matched':True,
        'initial_daily_row_fields':sorted(row.keys()),
        'execution_identifier_candidate_fields':[key for key in possible_ids if key in row],
        'execution_ids_unique_and_authenticated':verified_unique_execution_ids,
        'partial_fill_replay_verified':False,
        'historical_cumulative_order_snapshots_not_double_counted':True,
        'future_order_attribution_verified':False,
        'safe_to_enable_live_orders':False,
        'broker_orders_sent':0,
        'reason':'DAILY_FILL_API_ROW_MAY_BE_CUMULATIVE; EXECUTION_ID_AND_PARTIAL_FILL_REPLAY_NOT_AUTHENTICATED'
    }
