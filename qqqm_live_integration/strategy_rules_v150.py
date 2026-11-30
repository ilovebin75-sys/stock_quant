"""Pure, fail-closed QQQM strategy rules. No API calls, clock or order transmission.

Day 1 is the first *actual* live trading day, supplied by an externally
verified US market calendar; no cycle begins from an installation date.
Prices/EMAs must be from independently validated, completed daily bars.
"""
from decimal import Decimal, InvalidOperation, ROUND_FLOOR

class StrategyBlocked(ValueError):
    pass

def money(value, name):
    if isinstance(value, bool):
        raise StrategyBlocked(name + '_INVALID')
    try:
        x=Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise StrategyBlocked(name + '_INVALID')
    if not x.is_finite() or x <= 0:
        raise StrategyBlocked(name + '_INVALID')
    return x

def integer(value, name, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise StrategyBlocked(name + '_INVALID')
    return value

def decide(*, shares, average_cost_usd, latest_completed_close_usd,
           ema20_usd, ema60_usd, cycle_day, take_profit_already_executed,
           available_to_sell, has_unresolved_orders):
    """Returns proposed SELL signal, never an executable order.

    TP +25% relative to strategy cost. Strong trend => sell floor(25%),
    otherwise floor(50%). At cycle day 40, if no TP was executed, sell
    floor(25%). A zero-share result is NO_ACTION, not fractional trading.
    TP has priority over cycle end. No simultaneous sell intents.
    """
    shares=integer(shares,'SHARES')
    available_to_sell=integer(available_to_sell,'AVAILABLE_TO_SELL')
    cycle_day=integer(cycle_day,'CYCLE_DAY',minimum=1)
    if cycle_day>40:
        raise StrategyBlocked('CYCLE_DAY_OUT_OF_RANGE')
    if type(take_profit_already_executed) is not bool or type(has_unresolved_orders) is not bool:
        raise StrategyBlocked('FLAG_INVALID')
    if available_to_sell < shares:
        raise StrategyBlocked('BROKER_AVAILABLE_SHARES_BELOW_STRATEGY_SHARES')
    if has_unresolved_orders:
        raise StrategyBlocked('UNRESOLVED_ORDERS')
    avg=money(average_cost_usd,'AVERAGE_COST')
    close=money(latest_completed_close_usd,'COMPLETED_CLOSE')
    e20=money(ema20_usd,'EMA20')
    e60=money(ema60_usd,'EMA60')
    if shares==0:
        return {'signal':'NO_ACTION','reason':'NO_STRATEGY_SHARES','qty':0,'live_order_eligible':False}
    threshold=avg*Decimal('1.25')
    if close>=threshold and not take_profit_already_executed:
        strong=close>e60 and e20>e60
        fraction=Decimal('0.25') if strong else Decimal('0.50')
        qty=int((Decimal(shares)*fraction).to_integral_value(rounding=ROUND_FLOOR))
        return {'signal':'TAKE_PROFIT' if qty else 'NO_ACTION',
                'reason':'TP_STRONG_TREND_25_PERCENT' if strong else 'TP_WEAK_TREND_50_PERCENT',
                'qty':qty,'live_order_eligible':False}
    if cycle_day==40 and not take_profit_already_executed:
        qty=shares//4
        return {'signal':'CYCLE_END' if qty else 'NO_ACTION',
                'reason':'CYCLE_END_25_PERCENT','qty':qty,'live_order_eligible':False}
    return {'signal':'NO_ACTION','reason':'NO_SELL_CONDITION','qty':0,'live_order_eligible':False}

def audit():
    return {'status':'PURE_STRATEGY_RULES_AVAILABLE_NO_MARKET_DATA',
            'take_profit_threshold_pct':25,'strong_trend_sale_pct':25,
            'weak_trend_sale_pct':50,'cycle_end_sale_pct':25,
            'cycle_trading_days':40,'completed_daily_bar_required':True,
            'first_live_trading_day_not_set':True,
            'order_transport_connected':False,'live_order_eligible':False}
