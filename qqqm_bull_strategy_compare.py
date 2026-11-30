#!/usr/bin/env python3
"""QQQM A/D/H vs J/K bullish trend vs buy-and-hold; BACKTEST ONLY, no brokerage API."""
import argparse
from pathlib import Path
import pandas as pd
from qqqm_ema_h_compare import load_prices, run as run_legacy

def run_new(df, name, capital, start, end, fee, slip):
    cash=float(capital); shares=0; trades=[]; daily=[]
    rows=df.loc[start:end]
    if rows.empty: raise ValueError('Empty test period')
    prev_below=False
    for dt,r in rows.iterrows():
        p=float(r.close); below=p<float(r.e200)
        trend=p>float(r.e200) and float(r.e20)>float(r.e60)
        exit_signal=below and prev_below
        prev_below=below
        side='HOLD';qty=0;rule='NONE'
        if shares and exit_signal:
            side='SELL';qty=shares;rule='EMA200_2DAY_EXIT'
        elif trend and cash>=p*(1+fee+slip):
            # J enters fully on the first qualifying day.
            # K enters with 80% on the first day and deploys remaining cash
            # on subsequent bullish days. Both stay fully invested until exit.
            fraction=0.8 if name=='K' and shares==0 else 1.0
            qty=int((cash*fraction+1e-9)//(p*(1+fee+slip)))
            if qty>0: side='BUY';rule='BULL_ENTRY' if shares==0 else 'BULL_ADD'
        if qty:
            if side=='BUY': cash-=qty*p*(1+fee+slip);shares+=qty
            else: cash+=qty*p*(1-fee-slip);shares-=qty
            trades.append({'Date':dt.date().isoformat(),'Rule':rule,'Side':side,'Qty':qty,'Close':p,'SharesAfter':shares,'CashAfter':round(cash,4)})
        daily.append({'Date':dt.date().isoformat(),'Close':p,'Equity':cash+shares*p,'Cash':cash,'Shares':shares,'Rule':rule,'Executed':int(qty>0),'InvestedPct':100*shares*p/(cash+shares*p)})
    d=pd.DataFrame(daily);eq=d.Equity
    summary={'Strategy':name,'InitialCapital':capital,'FinalEquity':round(float(eq.iloc[-1]),2),'PnL':round(float(eq.iloc[-1]-capital),2),'ReturnPct':round(float(100*(eq.iloc[-1]/capital-1)),2),'MDDPct':round(float(100*(eq/eq.cummax()-1).min()),2),'Buys':sum(t['Side']=='BUY' for t in trades),'Sells':sum(t['Side']=='SELL' for t in trades),'RejectedBuys':0,'EndingShares':shares,'EndingCash':round(cash,2),'AverageInvestedPct':round(float(d.InvestedPct.mean()),2)}
    years=[];prev=capital
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        v=float(g.Equity.iloc[-1]);years.append({'Strategy':name,'Year':year,'StartEquity':round(prev,2),'EndEquity':round(v,2),'YearReturnPct':round(100*(v/prev-1),2)});prev=v
    return d,pd.DataFrame(trades,columns=['Date','Rule','Side','Qty','Close','SharesAfter','CashAfter']),summary,years

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--csv',help='QQQM historical CSV with Date and Close')
    ap.add_argument('--start',default='2021-08-02');ap.add_argument('--end',default='2026-11-05')
    ap.add_argument('--capital',type=float,default=31476.98)
    ap.add_argument('--fee',type=float,default=.0007);ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--out',default='qqqm_bull_results');a=ap.parse_args()
    df=load_prices(a.csv,a.end)
    if len(df.loc[df.index<pd.Timestamp(a.start)])<200: raise ValueError('Need 200 pre-start trading days for EMA warmup')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    summaries=[];years=[];curves=None
    for name in ('A','D','H','J','K','BUY_HOLD'):
        d,t,s,y=(run_new(df,name,a.capital,a.start,a.end,a.fee,a.slippage) if name in ('J','K') else run_legacy(df,name,a.capital,a.start,a.end,a.fee,a.slippage))
        if name not in ('J','K'):
            d['InvestedPct']=100*d.Shares*d.Close/d.Equity
            s['AverageInvestedPct']=round(float(d.InvestedPct.mean()),2)
        summaries.append(s);years+=y
        d.to_csv(out/f'daily_{name}.csv',index=False)
        t.to_csv(out/f'trades_{name}.csv',index=False)
        c=d[['Date','Equity']].rename(columns={'Equity':name})
        curves=c if curves is None else curves.merge(c,on='Date')
    pd.DataFrame(summaries).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(years).to_csv(out/'yearly.csv',index=False)
    curves.to_csv(out/'equity_curves.csv',index=False)
    try:
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,6))
        for name in ('A','D','H','J','K','BUY_HOLD'):
            ax.plot(pd.to_datetime(curves.Date),100*(curves[name]/a.capital-1),label=name)
        ax.set(title='QQQM bull-market strategies (close-fill assumption)',ylabel='Cumulative return (%)',xlabel='Date')
        ax.legend();ax.grid(alpha=.25);fig.tight_layout();fig.savefig(out/'comparison.png',dpi=160);plt.close(fig)
    except ImportError: pass
    print(pd.DataFrame(summaries).to_string(index=False));print('\nSaved to:',out.resolve())
    print('CAUTION: signals use same-day close and fill at that close; this is an optimistic execution assumption.')
if __name__=='__main__': main()
