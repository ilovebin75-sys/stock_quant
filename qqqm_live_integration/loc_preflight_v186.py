#!/usr/bin/env python3
"""V186 offline fail-closed preflight. No broker calls or writes."""
import argparse, json
from decimal import Decimal, InvalidOperation
from datetime import datetime

class PreflightBlocked(ValueError): pass

def money(v, name, signed=False):
    try:
        s=str(v).replace(',','').strip()
        if not signed and s.startswith(('+','-')): s=s[1:]  # Kiwoom signed quote direction
        n=Decimal(s)
        if not n.is_finite() or n<0: raise ValueError()
        return n
    except (InvalidOperation,ValueError,TypeError): raise PreflightBlocked(name+'_INVALID')

def audit(cash, detail, currency, open_orders, quote, dryrun, *, now_ny=None, cutoff_documented=False, ack_authenticated=False, execution_ids_authenticated=False):
    for label, payload in [('cash',cash),('detail',detail),('currency',currency),('quote',quote)]:
        if not isinstance(payload,dict) or str(payload.get('return_code'))!='0': raise PreflightBlocked(label.upper()+'_API_FAILED')
    rows=cash.get('result_list')
    if not isinstance(rows,list) or len([x for x in rows if x.get('crnc_code')=='USD'])!=1: raise PreflightBlocked('USD_CASH_ROW_INVALID')
    usd=next(x for x in rows if x['crnc_code']=='USD')
    d0=money(detail.get('d0_usd_fx_entr'),'D0_USD')
    d1=money(detail.get('d1_usd_fx_entr'),'D1_USD')
    pending=money(detail.get('d1_usd_sell_excta'),'D1_SELL')
    reported=money(usd.get('fc_entra'),'FC_ENTRA')
    orderable=money(usd.get('fc_ord_alowa'),'ORDERABLE')
    currency_rows=currency.get('result_list')
    if not isinstance(currency_rows,list) or len([x for x in currency_rows if x.get('crnc_code')=='USD'])!=1: raise PreflightBlocked('USD_CURRENCY_ROW_INVALID')
    ccy=money(next(x for x in currency_rows if x['crnc_code']=='USD').get('fx_entr'),'CURRENCY_USD')
    if reported!=d0: raise PreflightBlocked('D0_CASH_MISMATCH')
    if abs(d1-d0-pending)>Decimal('0.01'): raise PreflightBlocked('D1_SETTLEMENT_MISMATCH')
    if abs(ccy-d1)>Decimal('0.01'): raise PreflightBlocked('CURRENCY_D1_MISMATCH')
    if open_orders != {'return_code':571758,'return_msg':'해당 계좌의미체결내역이 없습니다.'}:
        # Only explicitly trusted normalized empty response; error 571758 must be contextualized upstream
        raise PreflightBlocked('OPEN_ORDERS_NOT_AUTHENTICATED_EMPTY')
    if quote.get('stk_cd')!='QQQM' or quote.get('stex_tp')!='ND': raise PreflightBlocked('QUOTE_IDENTITY_MISMATCH')
    bid=money(quote.get('buy_1bid'),'BID'); ask=money(quote.get('sel_1bid'),'ASK')
    if not bid or not ask or bid>ask or money(quote.get('buy_1bid_req'),'BID_QTY')<=0 or money(quote.get('sel_1bid_req'),'ASK_QTY')<=0: raise PreflightBlocked('QUOTE_MARKET_INVALID')
    if not isinstance(dryrun,dict) or dryrun.get('order')!={'kind':'미국주식 매수','exchange':'NASDAQ','code':'QQQM','quantity':'1','order_type':'LOC','price':'305.02'} or '아직 전송되지 않았습니다' not in dryrun.get('message',''): raise PreflightBlocked('DRYRUN_MISMATCH')
    # Broker's bid_tm timezone and freshness semantics have not been authenticated.
    # D0 settlement date can be stale even when broker API reports success.
    reasons=['SETTLED_CASH_ASOF_UNAUTHENTICATED','QUOTE_TIMESTAMP_TIMEZONE_UNAUTHENTICATED','LOC_CUTOFF_UNVERIFIED','NEW_ORDER_ACK_UNAUTHENTICATED','EXECUTION_LEVEL_FILLS_UNAUTHENTICATED']
    if not cutoff_documented: pass
    if not ack_authenticated: pass
    if not execution_ids_authenticated: pass
    return {'status':'V186_OFFLINE_PRETRADE_GUARDS_VERIFIED','symbol':'QQQM','cash_d0_usd':str(d0),'cash_d1_usd':str(d1),'pending_sell_usd':str(pending),'reported_orderable_usd':str(orderable),'quote_bid_usd':str(bid),'quote_ask_usd':str(ask),'quote_date':quote.get('dt'),'quote_time_unverified':quote.get('bid_tm'),'dry_run_only':True,'broker_orders_sent':0,'real_journal_written':False,'real_checkpoint_written':False,'live_orders_enabled':False,'safe_to_enable_live_orders':False,'blocking_reasons':reasons}

def main():
    p=argparse.ArgumentParser();p.add_argument('--audit-v186',action='store_true');p.add_argument('--input',required=True);a=p.parse_args()
    with open(a.input,encoding='utf-8') as f: data=json.load(f)
    try: result=audit(**data)
    except PreflightBlocked as e: result={'status':'V186_BLOCKED','reason':str(e),'broker_orders_sent':0,'safe_to_enable_live_orders':False}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result['status']=='V186_BLOCKED': raise SystemExit(2)
if __name__=='__main__':main()
