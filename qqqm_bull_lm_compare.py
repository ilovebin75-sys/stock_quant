#!/usr/bin/env python3
"""QQQM J/L/M and buy-hold comparison; research only, never places orders."""
import argparse
from pathlib import Path
import pandas as pd
from qqqm_ema_h_compare import load_prices
from qqqm_bull_strategy_compare import run_new

def run_variant(df, name, capital, start, end, fee, slip):
    cash=float(capital); shares=0; below_days=0; trades=[]; daily=[]
    for dt,r in df.loc[start:end].iterrows():
        price=float(r.close)
        below=price<float(r.e200)
        below_days=below_days+1 if below else 0
        trend=price>float(r.e200) and float(r.e20)>float(r.e60)
        action='HOLD'; rule='NONE'; qty=0
        if shares and name=='L' and below_days>=3:
            action='SELL'; rule='EMA200_3DAY_EXIT'; qty=shares
        elif shares and name=='M' and below_days>=5:
            action='SELL'; rule='EMA200_5DAY_EXIT'; qty=shares
        elif shares and name=='M' and below_days==2:
            qty=int(shares*.75)
            if qty: action='SELL'; rule='EMA200_2DAY_75PCT_EXIT'
        elif trend:
            qty=int((cash+1e-9)//(price*(1+fee+slip)))
            if qty: action='BUY'; rule='BULL_ENTRY' if shares==0 else 'BULL_ADD'
        if qty:
            if action=='BUY': cash-=qty*price*(1+fee+slip); shares+=qty
            else: cash+=qty*price*(1-fee-slip); shares-=qty
            trades.append({'Date':dt.date().isoformat(),'Rule':rule,'Side':action,'Qty':qty,'Close':price,'SharesAfter':shares,'CashAfter':round(cash,4)})
        equity=cash+shares*price
        daily.append({'Date':dt.date().isoformat(),'Close':price,'Equity':equity,'Cash':cash,'Shares':shares,'Rule':rule,'Executed':int(qty>0),'InvestedPct':100*shares*price/equity})
    d=pd.DataFrame(daily); eq=d.Equity
    summary={'Strategy':name,'InitialCapital':capital,'FinalEquity':round(float(eq.iloc[-1]),2),'PnL':round(float(eq.iloc[-1]-capital),2),'ReturnPct':round(100*(float(eq.iloc[-1])/capital-1),2),'MDDPct':round(100*float((eq/eq.cummax()-1).min()),2),'Buys':sum(t['Side']=='BUY' for t in trades),'Sells':sum(t['Side']=='SELL' for t in trades),'RejectedBuys':0,'EndingShares':shares,'EndingCash':round(cash,2),'AverageInvestedPct':round(float(d.InvestedPct.mean()),2)}
    years=[]; previous=capital
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        v=float(g.Equity.iloc[-1]);years.append({'Strategy':name,'Year':year,'StartEquity':round(previous,2),'EndEquity':round(v,2),'YearReturnPct':round(100*(v/previous-1),2)});previous=v
    return d,pd.DataFrame(trades,columns=['Date','Rule','Side','Qty','Close','SharesAfter','CashAfter']),summary,years

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--csv',help='Historical QQQM CSV with Date and Close')
    ap.add_argument('--start',default='2021-08-02');ap.add_argument('--end',default='2026-11-05')
    ap.add_argument('--capital',type=float,default=31476.98)
    ap.add_argument('--fee',type=float,default=.0007);ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--out',default='qqqm_bull_lm_results'); a=ap.parse_args()
    df=load_prices(a.csv,a.end)
    if len(df.loc[df.index<pd.Timestamp(a.start)])<200: raise ValueError('Need 200 pre-start trading days for EMA warmup')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    summaries=[];years=[];curves=None
    for name in ('J','L','M','BUY_HOLD'):
        d,t,s,y=run_variant(df,name,a.capital,a.start,a.end,a.fee,a.slippage) if name in ('L','M') else run_new(df,name,a.capital,a.start,a.end,a.fee,a.slippage) if name=='J' else __import__('qqqm_ema_h_compare').run(df,name,a.capital,a.start,a.end,a.fee,a.slippage)
        if name=='BUY_HOLD':
            d['InvestedPct']=100*d.Shares*d.Close/d.Equity
            s['AverageInvestedPct']=round(float(d.InvestedPct.mean()),2)
        summaries.append(s);years.extend(y)
        d.to_csv(out/f'daily_{name}.csv',index=False);t.to_csv(out/f'trades_{name}.csv',index=False)
        c=d[['Date','Equity']].rename(columns={'Equity':name})
        curves=c if curves is None else curves.merge(c,on='Date')
    pd.DataFrame(summaries).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(years).to_csv(out/'yearly.csv',index=False)
    curves.to_csv(out/'equity_curves.csv',index=False)
    print(pd.DataFrame(summaries).to_string(index=False))
    print('\nResults:',out.resolve())
    print('WARNING: same-day close signals and fills introduce look-ahead/execution bias. No live orders.')
if __name__=='__main__':main()
