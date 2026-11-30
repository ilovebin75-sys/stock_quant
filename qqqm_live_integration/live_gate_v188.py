#!/usr/bin/env python3
"""V188 fail-closed live read-only gate. NEVER submits orders or writes strategy DBs."""
import argparse, json, re, subprocess
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from live_readonly_capture_v187 import capture, amount

OPEN_CMD=['kiwoomcli','overseas','accounts','open-orders','--side','all','--pages','0','--profile','quant_bin','--format','json']

def inspect_open_orders(returncode, stdout, stderr):
    if returncode != 0:
        if '571758' in (stdout+' '+stderr) and '미체결내역이 없습니다' in (stdout+' '+stderr):
            return 'NO_OPEN_ORDERS_REPORTED', None
        return 'OPEN_ORDERS_QUERY_FAILED', None
    try: obj=json.loads(stdout)
    except json.JSONDecodeError: return 'OPEN_ORDERS_UNPARSEABLE',None
    if not isinstance(obj,dict) or str(obj.get('return_code'))!='0':
        return 'OPEN_ORDERS_API_FAILED',None
    rows=obj.get('result_list')
    if not isinstance(rows,list):return 'OPEN_ORDERS_SCHEMA_UNKNOWN',None
    return ('OPEN_ORDERS_PRESENT' if rows else 'NO_OPEN_ORDERS_REPORTED'),len(rows)

def evaluate(snapshot, open_status, open_count):
    reasons=list(snapshot['blocking_reasons'])
    if open_status!='NO_OPEN_ORDERS_REPORTED': reasons.append(open_status)
    ny=datetime.fromisoformat(snapshot['capture_ended_new_york'])
    cash=amount(snapshot.get('cash_d0_usd'))
    ask=amount(snapshot.get('quote_ask_usd'))
    if cash is None or ask is None or ask<=0:reasons.append('BUY_CASH_OR_PRICE_INVALID')
    elif cash<ask:reasons.append('D0_CASH_BELOW_ONE_SHARE_ASK')
    if ny.weekday()>=5:reasons.append('NY_WEEKEND')
    # Holiday/session validity and broker-specific LOC deadline are not authenticated.
    reasons.extend(['US_MARKET_CALENDAR_NOT_AUTHENTICATED','BROKER_LOC_CUTOFF_NOT_AUTHENTICATED'])
    return {'status':'V188_LIVE_READONLY_FAIL_CLOSED_VERIFIED',
      'capture_ended_new_york':snapshot['capture_ended_new_york'],
      'cash_d0_date':snapshot.get('cash_d0_date'),'cash_d0_usd':snapshot.get('cash_d0_usd'),
      'quote_date':snapshot.get('quote_date'),'quote_ask_usd':snapshot.get('quote_ask_usd'),
      'open_orders_status':open_status,'open_orders_count':open_count,
      'blocking_reasons':list(dict.fromkeys(reasons)),
      'broker_orders_sent':0,'real_journal_written':False,'real_checkpoint_written':False,
      'live_orders_enabled':False,'safe_to_enable_live_orders':False}

def run_live():
    snap=capture(True)
    try:
        r=subprocess.run(OPEN_CMD,capture_output=True,text=True,timeout=25,check=False)
        status,count=inspect_open_orders(r.returncode,r.stdout,r.stderr)
    except (OSError,subprocess.TimeoutExpired):status,count='OPEN_ORDERS_QUERY_FAILED',None
    return evaluate(snap,status,count)

def main():
    p=argparse.ArgumentParser(description='V188 read-only cash/quote/open-order gate; no order submission')
    p.add_argument('--capture-v188',action='store_true',required=True)
    p.parse_args()
    print(json.dumps(run_live(),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
