"""Pure, fail-closed cumulative-order snapshot replay; NO order transport or writes.

Broker rows may be cumulative order snapshots, NOT execution events. The
replay is suitable for deterministic synthetic tests, not broker authorization.
"""
from decimal import Decimal, InvalidOperation

class ReplayBlocked(ValueError):
    pass

def _integer(v, field):
    try:
        d = Decimal(str(v))
    except (TypeError, ValueError, InvalidOperation):
        raise ReplayBlocked(field + '_INVALID')
    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise ReplayBlocked(field + '_INVALID')
    return int(d)

def _price(v):
    try:
        d = Decimal(str(v))
    except (TypeError, ValueError, InvalidOperation):
        raise ReplayBlocked('PRICE_INVALID')
    if not d.is_finite() or d <= 0:
        raise ReplayBlocked('PRICE_INVALID')
    return d

def replay(snapshots, order_qty, *, order_no, side='BUY', prior_filled=0, prior_notional='0'):
    """Snapshots must be chronological, from one authenticated order.

    cntr_qty: cumulative filled shares; cntr_uv: cumulative average fill price.
    A decrease in quantity or cumulative notional, conflicting equal-quantity
    snapshots, identity change, or overfill is blocked. Returns deltas and
    a *candidate* checkpoint; caller must persist atomically separately.
    """
    qty = _integer(order_qty, 'ORDER_QTY')
    if qty < 1 or not str(order_no).strip() or side not in ('BUY','SELL'):
        raise ReplayBlocked('ORDER_IDENTITY_INVALID')
    filled = _integer(prior_filled, 'PRIOR_FILLED')
    try:
        notional = Decimal(str(prior_notional))
    except (InvalidOperation, TypeError, ValueError):
        raise ReplayBlocked('PRIOR_NOTIONAL_INVALID')
    if not notional.is_finite() or notional < 0 or filled > qty or (filled == 0 and notional != 0):
        raise ReplayBlocked('PRIOR_CHECKPOINT_INVALID')
    if not isinstance(snapshots, list) or not snapshots:
        raise ReplayBlocked('SNAPSHOTS_MISSING')
    deltas = []
    for index, row in enumerate(snapshots):
        if not isinstance(row, dict) or str(row.get('ord_no','')).strip() != str(order_no).strip():
            raise ReplayBlocked('ORDER_NUMBER_MISMATCH')
        if str(row.get('stk_cd','')).strip().upper() != 'QQQM':
            raise ReplayBlocked('SYMBOL_MISMATCH')
        broker_side = {'BUY':'매수','SELL':'매도'}[side]
        if str(row.get('slby_tp_nm','')).strip() != broker_side:
            raise ReplayBlocked('SIDE_MISMATCH')
        current = _integer(row.get('cntr_qty'), 'CUMULATIVE_FILLED')
        if current > qty or current < filled:
            raise ReplayBlocked('OVERFILL_OR_DECREASING_CUMULATIVE_QTY')
        if current == 0:
            if filled != 0:
                raise ReplayBlocked('ZERO_AFTER_FILL')
            continue
        average = _price(row.get('cntr_uv'))
        current_notional = average * current
        if current_notional < notional:
            raise ReplayBlocked('DECREASING_CUMULATIVE_NOTIONAL')
        if current == filled:
            if current_notional != notional:
                raise ReplayBlocked('CONFLICTING_SAME_QUANTITY_AVERAGE')
            continue
        delta_notional = current_notional - notional
        if delta_notional <= 0:
            raise ReplayBlocked('NONPOSITIVE_INCREMENTAL_NOTIONAL')
        deltas.append({'snapshot_index':index,'delta_qty':current-filled,
                       'delta_notional_usd':str(delta_notional),
                       'implied_delta_price_usd':str(delta_notional/(current-filled))})
        filled, notional = current, current_notional
    return {'status':'V160_CUMULATIVE_SNAPSHOT_REPLAY_SIMULATION_ONLY',
            'order_no':str(order_no),'side':side,'order_qty':qty,
            'checkpoint_filled_qty':filled,'checkpoint_notional_usd':str(notional),
            'new_deltas':deltas,'duplicate_snapshot_count':len(snapshots)-len(deltas),
            'broker_execution_ids_authenticated':False,
            'atomic_checkpoint_persistence_verified':False,
            'real_partial_fill_replay_verified':False,
            'safe_to_enable_live_orders':False,'broker_orders_sent':0}

def audit_initial(daily_payload, period_orders, initial_order_no='000042873'):
    if not isinstance(daily_payload,dict) or str(daily_payload.get('return_code')) != '0':
        raise ReplayBlocked('DAILY_QUERY_UNVERIFIED')
    rows = daily_payload.get('result_list')
    if not isinstance(rows,list) or not isinstance(period_orders,list):
        raise ReplayBlocked('BROKER_ROWS_UNVERIFIED')
    daily = [r for r in rows if isinstance(r,dict) and str(r.get('ord_no','')).strip()==initial_order_no]
    period = [r for r in period_orders if isinstance(r,dict) and str(r.get('ord_no','')).strip()==initial_order_no]
    if len(daily)!=1 or len(period)!=1:
        raise ReplayBlocked('INITIAL_ORDER_NOT_UNIQUE')
    if _integer(period[0].get('cntr_qty'),'PERIOD_FILLED') != 1:
        raise ReplayBlocked('INITIAL_PERIOD_QTY_MISMATCH')
    outcome = replay(daily,1,order_no=initial_order_no)
    if outcome['checkpoint_filled_qty'] != 1 or Decimal(outcome['checkpoint_notional_usd']) != Decimal('276.73'):
        raise ReplayBlocked('INITIAL_DAILY_QTY_OR_PRICE_MISMATCH')
    outcome['status']='V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED'
    outcome['synthetic_partial_fill_tests_only']=True
    outcome['reason']='INITIAL_ORDER_ONLY; NO AUTHENTICATED LIVE PARTIAL FILLS OR ATOMIC DURABLE CHECKPOINT'
    return outcome
