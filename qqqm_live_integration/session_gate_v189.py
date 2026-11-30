#!/usr/bin/env python3
"""V189 read-only US session audit. No orders, no operational DB writes."""
import argparse, json
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from live_gate_v188 import run_live

NY = ZoneInfo('America/New_York')

def calendar_audit(iso):
    import exchange_calendars as xc
    now = datetime.fromisoformat(iso)
    if now.tzinfo is None:
        raise ValueError('timezone-aware timestamp required')
    now = now.astimezone(NY)
    cal = xc.get_calendar('XNYS')
    day = now.date().isoformat()
    session = bool(cal.is_session(day))
    out = {'ny_date':day, 'ny_weekday':now.strftime('%A'), 'exchange_calendar':'XNYS',
           'calendar_package_version':xc.__version__, 'is_us_equity_trading_day':session,
           'is_regular_session_at_capture':False, 'session_open_new_york':None,
           'session_close_new_york':None, 'early_close':None,
           'loc_1530_before_market_close':False}
    if session:
        start=cal.session_open(day).to_pydatetime().astimezone(NY)
        end=cal.session_close(day).to_pydatetime().astimezone(NY)
        out.update(session_open_new_york=start.isoformat(),session_close_new_york=end.isoformat(),
                   is_regular_session_at_capture=start<=now<end,
                   early_close=(end.hour,end.minute)<(16,0),
                   loc_1530_before_market_close=(now.replace(hour=15,minute=30,second=0,microsecond=0)<end))
    return out

def evaluate_v189(base):
    cal=calendar_audit(base['capture_ended_new_york'])
    reasons=list(base['blocking_reasons'])
    if not cal['is_us_equity_trading_day']: reasons.append('US_EQUITY_MARKET_CLOSED')
    elif not cal['is_regular_session_at_capture']: reasons.append('OUTSIDE_REGULAR_SESSION')
    if not cal['loc_1530_before_market_close']: reasons.append('STRATEGY_1530_NOT_BEFORE_EXCHANGE_CLOSE')
    # Exchange schedule cannot establish broker-specific LOC acceptance cutoff.
    reasons=[r for r in reasons if r!='US_MARKET_CALENDAR_NOT_AUTHENTICATED']
    reasons.extend(['BROKER_LOC_CUTOFF_NOT_AUTHENTICATED','BROKER_LOC_ACCEPTANCE_UNVERIFIED'])
    return {**base, 'status':'V189_LIVE_READONLY_SESSION_AUDIT_COMPLETED',
            'calendar_audit':cal,'blocking_reasons':list(dict.fromkeys(reasons)),
            'broker_orders_sent':0,'real_journal_written':False,
            'real_checkpoint_written':False,'live_orders_enabled':False,
            'safe_to_enable_live_orders':False}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--capture-v189',action='store_true',required=True)
    p.parse_args()
    try:
        result=evaluate_v189(run_live())
    except Exception as exc:
        result={'status':'V189_BLOCKED','reason':'CALENDAR_OR_CAPTURE_ERROR',
                'error_type':type(exc).__name__,'broker_orders_sent':0,
                'live_orders_enabled':False,'safe_to_enable_live_orders':False}
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
