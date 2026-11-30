"""Read-only XNYS session and QQQM A/B intent planner. NEVER transmits orders."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

class BuyPlanBlocked(ValueError): pass

def amount(value, label):
    try: v=Decimal(str(value))
    except (InvalidOperation, TypeError): raise BuyPlanBlocked(label+'_INVALID')
    if not v.is_finite() or v<=0: raise BuyPlanBlocked(label+'_INVALID')
    return v

def get_calendar():
    try:
        import exchange_calendars as xc
        return xc.get_calendar('XNYS')
    except Exception as exc: raise BuyPlanBlocked('XNYS_CALENDAR_UNAVAILABLE') from exc

def session_info(now=None, first_live_date=None):
    now=now or datetime.now(ZoneInfo('America/New_York'))
    if now.tzinfo is None: raise BuyPlanBlocked('NAIVE_TIME')
    ny=now.astimezone(ZoneInfo('America/New_York'))
    cal=get_calendar(); today=ny.date().isoformat()
    is_session=bool(cal.is_session(today))
    session_day=None
    if first_live_date is not None:
        try: start=date.fromisoformat(first_live_date)
        except (ValueError, TypeError): raise BuyPlanBlocked('INVALID_FIRST_LIVE_DATE')
        if start>ny.date() or not cal.is_session(start.isoformat()): raise BuyPlanBlocked('FIRST_LIVE_DATE_NOT_PAST_SESSION')
        session_day=len(cal.sessions_in_range(start.isoformat(),today))
    open_ny=close_ny=None
    if is_session:
        open_ny=cal.session_open(today).tz_convert('America/New_York').isoformat()
        close_ny=cal.session_close(today).tz_convert('America/New_York').isoformat()
    return {'calendar':'XNYS','date_ny':today,'is_trading_session':is_session,
            'session_open_ny':open_ny,'session_close_ny':close_ny,
            'first_live_trading_day':first_live_date,'cycle_day':session_day,
            'cycle_started':first_live_date is not None}

def plan_buys(*, avg_cost_usd, reference_price_usd, now, first_live_date,
              a_order_exists=False,b_order_exists=False,unresolved_orders=False,
              cash_verified=False, broker_order_type_verified=False):
    """Decision-only: no live market-data retrieval or order submission."""
    session=session_info(now,first_live_date)
    avg=amount(avg_cost_usd,'AVG_COST'); price=amount(reference_price_usd,'REFERENCE_PRICE')
    if not session['cycle_started']: raise BuyPlanBlocked('LIVE_CYCLE_NOT_STARTED')
    if not session['is_trading_session']: raise BuyPlanBlocked('US_MARKET_CLOSED')
    day=session['cycle_day']
    if day<1 or day>40: raise BuyPlanBlocked('CYCLE_OUTSIDE_1_TO_40')
    if unresolved_orders: raise BuyPlanBlocked('UNRESOLVED_ORDERS')
    # 15:30 New York is a planning checkpoint, not an exchange-confirmed LOC cutoff.
    checkpoint=now.astimezone(ZoneInfo('America/New_York')).replace(hour=15,minute=30,second=0,microsecond=0)
    a_limit=(price*Decimal('1.10')).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    b_limit=avg-Decimal('1.00')
    if b_limit<=0: raise BuyPlanBlocked('B_LIMIT_NONPOSITIVE')
    return {'status':'READ_ONLY_BUY_PLAN_NO_ORDER_TRANSPORT', 'cycle_day':day,
            'a':{'qty':1,'type':'LOC','reference_limit_usd':str(a_limit),
                 'planning_checkpoint_ny':checkpoint.isoformat(),'already_ordered':bool(a_order_exists)},
            'b':{'qty':1,'type':'LIMIT','limit_usd':str(b_limit.quantize(Decimal('0.01'))),
                 'already_ordered':bool(b_order_exists)},
            'submission_allowed':False,
            'blocking_reasons':['CASH_NOT_VERIFIED' if not cash_verified else 'ORDER_TRANSPORT_DISABLED',
                                'ORDER_TYPE_NOT_BROKER_VERIFIED' if not broker_order_type_verified else 'ORDER_TRANSPORT_DISABLED',
                                'LIVE_ACK_NOT_VERIFIED','FILL_RECOVERY_NOT_VERIFIED']}

def audit():
    info=session_info()
    return {'status':'XNYS_CALENDAR_AVAILABLE_BUY_PLANNER_READ_ONLY',**info,
            'a_qty_per_day':1,'b_qty_per_day':1,'b_limit_below_avg_usd':'1.00',
            'a_loc_reference_multiplier':'1.10','a_checkpoint_ny':'15:30',
            'market_price_verified':False,'broker_order_type_verified':False,
            'cash_verified':False,'order_transport_connected':False,'live_order_eligible':False}
