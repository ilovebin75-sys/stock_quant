"""Fail-closed, read-only QQQM position projection from authenticated broker order history.

No trading permissions, no DB mutations. Additional broker orders must be explicitly
attributed to durable journal intents by the caller before their positions are trusted.
"""
from decimal import Decimal, InvalidOperation

class AccountingBlocked(Exception):
    pass

def number(row, key):
    try:
        value = Decimal(str(row[key]).strip())
    except (KeyError, InvalidOperation, ValueError, TypeError):
        raise AccountingBlocked('INVALID_' + key.upper())
    if not value.is_finite() or value < 0:
        raise AccountingBlocked('INVALID_' + key.upper())
    return value

def integer(row, key):
    value = number(row, key)
    if value != value.to_integral_value():
        raise AccountingBlocked('NON_INTEGER_' + key.upper())
    return int(value)

def project(orders, initial_order='000042873', allowed_order_ids=None):
    """Compute from cumulative per-order fills, never sum duplicate snapshots.

    Broker order history cntr_qty is cumulative, not an individual execution.
    Average cost excludes fees; proceeds from sales do not change remaining basis.
    Reject partial fills without a verified per-fill cost basis and reject unknown orders.
    """
    allowed = set(allowed_order_ids or ()) | {initial_order}
    if not isinstance(orders, list) or not orders:
        raise AccountingBlocked('NO_BROKER_ORDERS')
    unique = set()
    positions = 0
    basis = Decimal('0')
    filled_buy = filled_sell = 0
    initial_found = False
    events = []
    for row in sorted(orders, key=lambda r: (str(r.get('ord_dt','')), str(r.get('ord_time','')), str(r.get('ord_no','')))):
        if not isinstance(row, dict) or str(row.get('stk_cd','')).strip().upper() != 'QQQM':
            raise AccountingBlocked('INVALID_SYMBOL')
        date = str(row.get('ord_dt','')).strip()
        order = str(row.get('ord_no','')).strip()
        if len(date) != 8 or not date.isdigit() or not order:
            raise AccountingBlocked('ORDER_ID_INVALID')
        identity = (date, order)
        if identity in unique:
            raise AccountingBlocked('DUPLICATE_ORDER')
        unique.add(identity)
        if order not in allowed:
            raise AccountingBlocked('UNATTRIBUTED_ORDER_' + order)
        side = str(row.get('slby_tp_nm','')).strip()
        if side not in ('매수','매도'):
            raise AccountingBlocked('UNKNOWN_SIDE')
        ordered = integer(row, 'ord_qty')
        filled = integer(row, 'cntr_qty')
        remaining = integer(row, 'ord_remnq')
        cancelled = integer(row, 'cncl_qty')
        if filled > ordered or remaining > ordered or cancelled > ordered or filled + remaining + cancelled > ordered:
            raise AccountingBlocked('INCONSISTENT_QUANTITIES')
        if order == initial_order:
            if initial_found or side != '매수' or filled != 1 or number(row, 'cntr_uv') != Decimal('276.73') or date != '20261105':
                raise AccountingBlocked('INITIAL_ORDER_MISMATCH')
            initial_found = True
        if filled:
            if remaining:
                # A partially filled order may have a valid weighted average, but
                # only process after the broker's fill aggregation is verified.
                raise AccountingBlocked('PARTIAL_ORDER_NEEDS_FILL_LEVEL_RECONCILIATION')
            price = number(row, 'cntr_uv')
            if price <= 0:
                raise AccountingBlocked('NONPOSITIVE_FILL_PRICE')
            if side == '매수':
                basis += filled * price
                positions += filled
                filled_buy += filled
            else:
                if filled > positions:
                    raise AccountingBlocked('SELL_EXCEEDS_STRATEGY_POSITION')
                avg = basis / Decimal(positions)
                basis -= avg * filled
                positions -= filled
                if positions == 0:
                    basis = Decimal('0')
                filled_sell += filled
            events.append({'order_no':order,'date':date,'side':'BUY' if side == '매수' else 'SELL',
                           'filled_shares':filled,'average_fill_price_usd':str(price),
                           'shares_after':positions})
    if not initial_found:
        raise AccountingBlocked('INITIAL_ORDER_MISSING')
    avg = (basis / Decimal(positions)) if positions else Decimal('0')
    return {'status':'BROKER_ORDER_HISTORY_POSITION_PROJECTED_READ_ONLY',
            'strategy_qqqm_shares':positions,
            'strategy_average_cost_usd':str(avg.quantize(Decimal('0.000001'))),
            'remaining_cost_basis_usd':str(basis.quantize(Decimal('0.000001'))),
            'cumulative_bought_shares':filled_buy,'cumulative_sold_shares':filled_sell,
            'verified_order_count':len(unique),'verified_filled_orders':len(events),
            'fill_accounting_method':'BROKER_CUMULATIVE_ORDER_AVERAGE_NOT_INDIVIDUAL_EXECUTIONS',
            'live_order_eligible':False}
