#!/usr/bin/env python3
"""V187 read-only live broker snapshot; no orders, no database writes.
Broker quote bid_tm timezone semantics and cash settlement remain unverified.
"""
import argparse, json, subprocess, sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation

COMMANDS = {
 "cash": ["kiwoomcli","overseas","accounts","cash","--profile","quant_bin","--format","json"],
 "detail": ["kiwoomcli","overseas","accounts","cash-detail","--profile","quant_bin","--format","json"],
 "quote": ["kiwoomcli","overseas","orderbooks","list","--exchange","NASDAQ","--code","QQQM","--profile","quant_bin","--format","json"],
}
def amount(value, *, directional=False):
 s=str(value).strip().replace(",", "")
 if directional and s[:1] in ("+","-"):s=s[1:]
 try: v=Decimal(s)
 except (InvalidOperation,ValueError):return None
 return v if v.is_finite() and v>=0 else None

def evaluate(responses, start_utc, end_utc):
 reasons=[]
 ny=ZoneInfo("America/New_York")
 start_ny=start_utc.astimezone(ny);end_ny=end_utc.astimezone(ny)
 if (end_utc-start_utc).total_seconds()>30:reasons.append("READONLY_COLLECTION_TOO_SLOW")
 cash=responses.get("cash",{});detail=responses.get("detail",{});quote=responses.get("quote",{})
 for k,v in responses.items():
  if not isinstance(v,dict) or str(v.get("return_code"))!="0":reasons.append(k.upper()+"_API_FAILED")
 rows=cash.get("result_list",[]) if isinstance(cash,dict) else []
 usd=[x for x in rows if isinstance(x,dict) and x.get("crnc_code")=="USD"] if isinstance(rows,list) else []
 d0=amount(detail.get("d0_usd_fx_entr"));d1=amount(detail.get("d1_usd_fx_entr"));pending=amount(detail.get("d1_usd_sell_excta"))
 reported=amount(usd[0].get("fc_entra")) if len(usd)==1 else None
 orderable=amount(usd[0].get("fc_ord_alowa")) if len(usd)==1 else None
 if any(x is None for x in (d0,d1,pending,reported,orderable)):reasons.append("USD_CASH_FIELDS_INVALID")
 elif d0!=reported or abs(d1-d0-pending)>Decimal("0.01"):reasons.append("CASH_SETTLEMENT_INCONSISTENT")
 asof=detail.get("d0_setl_dt")
 if asof!=end_ny.strftime("%Y%m%d"):reasons.append("CASH_D0_DATE_NOT_CURRENT_NY")
 # A matching D0 date does not prove that the balance is cleared/settled.
 reasons.append("SETTLED_CASH_PROVENANCE_UNAUTHENTICATED")
 if quote.get("stk_cd")!="QQQM" or quote.get("stex_tp")!="ND":reasons.append("QUOTE_IDENTITY_MISMATCH")
 bid=amount(quote.get("buy_1bid"),directional=True);ask=amount(quote.get("sel_1bid"),directional=True)
 bid_qty=amount(quote.get("buy_1bid_req"));ask_qty=amount(quote.get("sel_1bid_req"))
 if any(x is None or x<=0 for x in (bid,ask,bid_qty,ask_qty)) or (bid is not None and ask is not None and bid>ask):reasons.append("QUOTE_INVALID")
 if quote.get("dt")!=end_ny.strftime("%Y%m%d"):reasons.append("QUOTE_DATE_NOT_CURRENT_NY")
 # bid_tm has no authenticated timezone or last-update semantics; never infer freshness.
 reasons.extend(["QUOTE_TIMESTAMP_TIMEZONE_UNAUTHENTICATED","LOC_CUTOFF_UNVERIFIED","NEW_ORDER_ACK_UNAUTHENTICATED","EXECUTION_LEVEL_FILLS_UNAUTHENTICATED"])
 return {"status":"V187_LIVE_READONLY_CAPTURE_COMPLETED" if all(str(responses.get(k,{}).get("return_code"))=="0" for k in COMMANDS) else "V187_READONLY_CAPTURE_INCOMPLETE",
 "capture_started_utc":start_utc.isoformat(),"capture_ended_utc":end_utc.isoformat(),"capture_ended_new_york":end_ny.isoformat(),"cash_d0_date":asof,"cash_d0_usd":str(d0) if d0 is not None else None,"cash_d1_usd":str(d1) if d1 is not None else None,"pending_sell_usd":str(pending) if pending is not None else None,"reported_orderable_usd":str(orderable) if orderable is not None else None,"quote_date":quote.get("dt"),"quote_bid_time_unverified":quote.get("bid_tm"),"quote_bid_usd":str(bid) if bid is not None else None,"quote_ask_usd":str(ask) if ask is not None else None,"blocking_reasons":list(dict.fromkeys(reasons)),"broker_orders_sent":0,"real_journal_written":False,"real_checkpoint_written":False,"live_orders_enabled":False,"safe_to_enable_live_orders":False}

def capture(run):
 start=datetime.now(timezone.utc);responses={}
 for name,cmd in COMMANDS.items():
  if not run:continue
  try:
   r=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=25,check=False)
   if r.returncode:responses[name]={"return_code":"CLI_ERROR","error_type":"READ_ONLY_QUERY_FAILED"};continue
   responses[name]=json.loads(r.stdout)
  except (OSError,subprocess.TimeoutExpired,json.JSONDecodeError):responses[name]={"return_code":"CLI_ERROR","error_type":"READ_ONLY_QUERY_FAILED"}
 end=datetime.now(timezone.utc)
 return evaluate(responses,start,end)

def main():
 p=argparse.ArgumentParser(description="V187 read-only broker snapshot; NEVER submits orders")
 p.add_argument("--capture-v187",action="store_true",required=True)
 args=p.parse_args()
 print(json.dumps(capture(args.capture_v187),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
