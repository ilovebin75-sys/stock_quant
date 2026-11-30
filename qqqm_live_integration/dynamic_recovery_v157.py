"""Read-only order-history position projection with strict attribution.

Not an execution ledger: cumulative order snapshots are insufficient to authenticate
partial-fill chronology. No order submission or database mutations.
"""
from decimal import Decimal, InvalidOperation

class RecoveryBlocked(Exception):
    pass

def dec(value, name):
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise RecoveryBlocked('INVALID_' + name)
    if not d.is_finite() or d < 0:
        raise RecoveryBlocked('INVALID_' + name)
    return d

def integer(value, name):
    d = dec(value, name)
    if d != d.to_integral_value():
        raise RecoveryBlocked('NON_INTEGER_' + name)
    return int(d)

def project_history(rows, allowed_order_ids=(), initial_order='000042873'):
    if not isinstance(rows, list) or not rows:
        raise RecoveryBlocked('MISSING_HISTORY')
    allowed = set(allowed_order_ids) | {initial_order}
    if any(not isinstance(x, str) or not x.strip() for x in allowed):
        raise RecoveryBlocked('INVALID_ATTRIBUTION')
    seen = set()
    position = 0
    basis = Decimal('0')
    initial_count = 0
    events = []
    for row in sorted(rows, key=lambda r: (str(r.get('ord_dt','')), str(r.get('ord_time','')), str(r.get('ord_no','')))):
        if not isinstance(row, dict) or str(row.get('stk_cd','')).strip().upper() != 'QQQM':
            raise RecoveryBlocked('INVALID_SYMBOL')
        order = str(row.get('ord_no','')).strip()
        date = str(row.get('ord_dt','')).strip()
        if not order or len(date) != 8 or not date.isdigit():
            raise RecoveryBlocked('INVALID_ORDER_ID_OR_DATE')
        key = (date, order)
        if key in seen:
            raise RecoveryBlocked('DUPLICATE_ORDER_SNAPSHOT')
        seen.add(key)
        if order not in allowed:
            raise RecoveryBlocked('UNATTRIBUTED_QQQM_ORDER')
        side = str(row.get('slby_tp_nm','')).strip()
        if side not in ('매수', '매도'):
            raise RecoveryBlocked('UNKNOWN_ORDER_SIDE')
        ordered = integer(row.get('ord_qty'), 'ORDER_QTY')
        filled = integer(row.get('cntr_qty'), 'FILLED_QTY')
        remaining = integer(row.get('ord_remnq'), 'REMAINING_QTY')
        cancelled = integer(row.get('cncl_qty'), 'CANCELLED_QTY')
        if ordered < 1 or filled + remaining + cancelled > ordered:
            raise RecoveryBlocked('ORDER_QUANTITY_INCONSISTENT')
        if remaining:
            raise RecoveryBlocked('OPEN_OR_PARTIAL_ORDER_REQUIRES_EXECUTION_LEVEL_RECOVERY')
        if 0 < filled < ordered and cancelled == 0:
            raise RecoveryBlocked('PARTIAL_FILL_UNRESOLVED')
        price = dec(row.get('cntr_uv'), 'FILL_PRICE') if filled else Decimal('0')
        if filled and price == 0:
            raise RecoveryBlocked('ZERO_FILL_PRICE')
        if order == initial_order:
            initial_count += 1
            if (date != '20261105' or side != '매수' or ordered != 1 or filled != 1
                    or cancelled != 0 or price != Decimal('276.73')):
                raise RecoveryBlocked('INITIAL_ORDER_MISMATCH')
        if filled:
            if side == '매수':
                basis += price * filled
                position += filled
            else:
                if filled > position:
                    raise RecoveryBlocked('SELL_EXCEEDS_STRATEGY_POSITION')
                basis -= basis / Decimal(position) * filled
                position -= filled
                if position == 0:
                    basis = Decimal('0')
            events.append({'date':date,'order_no':order,'side':'BUY' if side=='매수' else 'SELL',
                           'filled_qty':filled,'shares_after':position})
    if initial_count != 1:
        raise RecoveryBlocked('INITIAL_ORDER_NOT_UNIQUE')
    return {'status':'COMPLETE_ORDER_HISTORY_PROJECTION_READ_ONLY',
            'strategy_qqqm_shares':position,
            'strategy_average_cost_usd':str((basis / position if position else Decimal('0')).quantize(Decimal('0.000001'))),
            'remaining_cost_basis_usd':str(basis.quantize(Decimal('0.000001'))),
            'verified_order_count':len(seen), 'filled_event_count':len(events),
            'partial_fill_recovery_verified':False,
            'fill_accounting_method':'CUMULATIVE_BROKER_ORDER_AVERAGE_NOT_EXECUTION_LEVEL',
            'live_order_eligible':False}

def audit(rows, broker_qty, ledger_qty, journal_count):
    # Existing live integration still assumes the initial-only state. Explicitly
    # fail closed rather than imply that this diagnostic enables future orders.
    projection = project_history(rows)
    if projection['strategy_qqqm_shares'] != broker_qty or broker_qty != ledger_qty:
        raise RecoveryBlocked('BROKER_LEDGER_DYNAMIC_POSITION_MISMATCH')
    if journal_count != 0:
        raise RecoveryBlocked('JOURNAL_ATTRIBUTION_NOT_YET_CONNECTED')
    projection['broker_balance_matched'] = True
    projection['journal_attribution_verified_for_future_orders'] = False
    projection['reason'] = 'INITIAL_ONLY_VERIFIED_FUTURE_FILLS_REQUIRE_DURABLE_ATTRIBUTION_AND_EXECUTION_LEVEL_AUDIT'
    return projection
