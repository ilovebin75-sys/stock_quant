#!/usr/bin/env python3
"""QQQM EMA backtest. Research only; no live orders."""
import argparse
import math
from pathlib import Path
import pandas as pd

def run(data, start, end):
    df=data.copy()
    df.columns=[str(c).strip().lower() for c in df.columns]
    if 'date' in df.columns:
        df['date']=pd.to_datetime(df['date']);df=df.set_index('date')
    elif not isinstance(df.index,pd.DatetimeIndex):
        raise ValueError('CSV must contain Date and Close columns')
    df=df.sort_index()
    df.index=pd.to_datetime(df.index).tz_localize(None) if df.index.tz is not None else pd.to_datetime(df.index)
    if 'close' not in df: raise ValueError('Close column required')
    df['close']=pd.to_numeric(df['close'].astype(str).str.replace(',',''),errors='coerce')
    df=df.dropna(subset=['close'])
    if len(df.loc[df.index < start]) < 200: raise ValueError('At least 200 pre-2026 daily prices needed for EMA warmup')
    for n in (5,10,20,30,60,200): df[f'ema{n}']=df.close.ewm(span=n,adjust=False).mean()
    shares=0; cash=0.; buys=0;sells=0;logs=[];daily=[]
    for dt,r in df.loc[start:end].iterrows():
        p=r['close']; e=lambda n:r[f'ema{n}']; rule=0;side='HOLD';qty=0
        if p>e(200):
            if e(5)>e(10) and p>e(10): rule=1;side='BUY';qty=3
            elif e(5)>e(10) and e(20)<p<e(10): rule=2;side='SELL';qty=shares//2
            elif e(5)<e(10) and e(10)<e(20)<p: rule=3;side='BUY';qty=3
            elif e(60)<p<e(20)<e(10): rule=4;side='SELL';qty=shares//2
            elif e(5)<e(30)<p<e(20): rule=5;side='BUY';qty=3
            elif e(60)<p<e(30)<e(10)<e(20): rule=6;side='SELL';qty=shares//2
        if rule and qty:
            if side=='BUY': shares+=qty;cash-=qty*p;buys+=1
            else: shares-=qty;cash+=qty*p;sells+=1
            logs.append({'Date':dt.date().isoformat(),'Rule':rule,'Side':side,'Qty':qty,'Close':round(p,4),'SharesAfter':shares,'CashFlowBalance':round(cash,2),'EquityPnL':round(cash+shares*p,2)})
        daily.append({'Date':dt.date().isoformat(),'Close':p,'Shares':shares,'CashFlowBalance':cash,'EquityPnL':cash+shares*p,'RuleMatched':rule})
    trades=pd.DataFrame(logs,columns=['Date','Rule','Side','Qty','Close','SharesAfter','CashFlowBalance','EquityPnL'])
    curve=pd.DataFrame(daily)
    invested=-sum(-x['Qty']*x['Close'] if x['Side']=='BUY' else 0 for x in logs)
    proceeds=sum(x['Qty']*x['Close'] for x in logs if x['Side']=='SELL')
    last=float(curve.iloc[-1].Close) if len(curve) else float('nan')
    pnl=cash+shares*last
    peak_funding=max([0]+[-x for x in curve.CashFlowBalance]) if len(curve) else 0
    summary=pd.DataFrame([{'start':start,'end':end,'buy_trades':buys,'sell_trades':sells,'buy_amount':round(invested,2),'sell_proceeds':round(proceeds,2),'ending_shares':shares,'last_close':last,'ending_market_value':round(shares*last,2),'total_pnl_ex_dividends':round(pnl,2),'peak_net_capital_required':round(peak_funding,2),'pnl_over_peak_capital_pct':round(100*pnl/peak_funding,2) if peak_funding else None}])
    return trades,curve,summary

def main():
    a=argparse.ArgumentParser();a.add_argument('--csv',help='Local CSV with Date, Close; at least 2025 and 2026');a.add_argument('--start',default='2026-01-01');a.add_argument('--end',default='2026-11-05');a.add_argument('--out',default='qqqm_ema_results');args=a.parse_args()
    if args.csv: df=pd.read_csv(args.csv)
    else:
        try: import yfinance as yf
        except ImportError: raise SystemExit('Install: python3 -m pip install yfinance pandas')
        df=yf.download('QQQM',start='2024-01-01',end=(pd.Timestamp(args.end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),auto_adjust=False,progress=False)
        if isinstance(df.columns,pd.MultiIndex):df.columns=df.columns.get_level_values(0)
        df=df.reset_index()
        if df.empty:raise SystemExit('Price download returned no rows. Provide --csv instead.')
    t,c,s=run(df,args.start,args.end)
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    t.to_csv(out/'trades.csv',index=False,encoding='utf-8-sig');c.to_csv(out/'daily.csv',index=False,encoding='utf-8-sig');s.to_csv(out/'summary.csv',index=False,encoding='utf-8-sig')
    print(s.to_string(index=False));print(f'Files saved in {out.resolve()}')
if __name__=='__main__':main()
