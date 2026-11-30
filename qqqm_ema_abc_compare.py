#!/usr/bin/env python3
"""Research-only QQQM A/B/C EMA comparison. Never submits orders."""
import argparse
from pathlib import Path
import pandas as pd

PERIODS=(5,10,20,30,60,200)

def prices(end, csv=None):
    if csv:
        d=pd.read_csv(csv)
    else:
        import yfinance as yf
        d=yf.download('QQQM',start='2023-01-01',end=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),auto_adjust=False,progress=False)
        if isinstance(d.columns,pd.MultiIndex): d.columns=d.columns.get_level_values(0)
        d=d.reset_index()
    d.columns=[str(c).strip().lower() for c in d.columns]
    if not {'date','close'}.issubset(d.columns): raise ValueError('CSV requires Date, Close')
    d['date']=pd.to_datetime(d['date']).dt.tz_localize(None)
    d['close']=pd.to_numeric(d['close'],errors='coerce')
    d=d.dropna(subset=['close']).sort_values('date').drop_duplicates('date').set_index('date')
    if len(d[d.index<'2026-01-01'])<200:raise ValueError('At least 200 pre-2026 daily closing prices required')
    for n in PERIODS:d[f'e{n}']=d.close.ewm(span=n,adjust=False).mean()
    return d

def decide(r,prev,variant):
    p=r.close;e=lambda n:r[f'e{n}']
    if variant=='B' and prev is not None:
        if prev.close>=prev.e200 and p<e(200):return 10,'SELL',.50
        if prev.close>=prev.e60 and p<e(60) and p>e(200):return 9,'SELL',.25
    if p>e(200):
        if e(5)>e(10) and p>e(10):return 1,'BUY',3
        if e(5)>e(10) and e(20)<p<e(10):return 2,'SELL',.25 if variant=='C' else .50
        if e(5)<e(10) and e(10)<e(20)<p:return 3,'BUY',3
        if e(60)<p<e(20)<e(10):return 4,'SELL',.25 if variant=='C' else .50
        if e(5)<e(30)<p<e(20):return 5,'BUY',3
        if e(60)<p<e(30)<e(10)<e(20):return 6,'SELL',.25 if variant=='C' else .50
        if variant=='B':
            if e(5)>e(10)>e(20)>e(60):return 7,'BUY',3
            if prev is not None and prev.close<=prev.e20 and p>e(20) and e(20)>e(60):return 8,'BUY',3
    return 0,'HOLD',0

def simulate(df,variant,capital,start,end):
    view=df.loc[start:end];cash=float(capital);shares=0;rows=[];trades=[];prev=None
    for dt,r in view.iterrows():
        rule,side,amount=decide(r,prev,variant)
        qty=0
        if side=='BUY':qty=3 if cash+1e-8>=3*r.close else 0
        if side=='SELL':qty=int(shares*amount)
        if qty:
            if side=='BUY':cash-=qty*r.close;shares+=qty
            else:cash+=qty*r.close;shares-=qty
            trades.append(dict(Date=dt.date().isoformat(),Rule=rule,Side=side,Qty=qty,Price=round(r.close,4),Cash=round(cash,2),Shares=shares))
        rows.append(dict(Date=dt.date().isoformat(),Close=r.close,Equity=cash+shares*r.close,Cash=cash,Shares=shares,Rule=rule,Executed=int(qty>0)))
        prev=r
    curve=pd.DataFrame(rows);eq=curve.Equity
    mdd=(eq/eq.cummax()-1).min()*100
    return trades,curve,dict(Strategy=variant,InitialCapital=capital,FinalEquity=round(eq.iloc[-1],2),PnL=round(eq.iloc[-1]-capital,2),ReturnPct=round(100*(eq.iloc[-1]/capital-1),2),MDDPct=round(mdd,2),Buys=sum(x['Side']=='BUY' for x in trades),Sells=sum(x['Side']=='SELL' for x in trades),EndingShares=shares)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--csv');ap.add_argument('--capital',type=float,default=31476.98);ap.add_argument('--start',default='2026-01-01');ap.add_argument('--end',default='2026-11-05');ap.add_argument('--out',default='qqqm_ema_abc_results');a=ap.parse_args()
    d=prices(a.end,a.csv);out=Path(a.out);out.mkdir(exist_ok=True,parents=True)
    results=[];curves=[]
    for v in 'ABC':
        t,c,s=simulate(d,v,a.capital,a.start,a.end);results.append(s);curves.append(c[['Date','Equity']].rename(columns={'Equity':v}));pd.DataFrame(t,columns=['Date','Rule','Side','Qty','Price','Cash','Shares']).to_csv(out/f'trades_{v}.csv',index=False);c.to_csv(out/f'daily_{v}.csv',index=False)
    p=d.loc[a.start:a.end].close
    n=int(a.capital//p.iloc[0]);end_equity=a.capital-n*p.iloc[0]+n*p.iloc[-1];eq=a.capital-n*p.iloc[0]+n*p
    results.append(dict(Strategy='BUY_HOLD',InitialCapital=a.capital,FinalEquity=round(end_equity,2),PnL=round(end_equity-a.capital,2),ReturnPct=round(100*(end_equity/a.capital-1),2),MDDPct=round(100*(eq/eq.cummax()-1).min(),2),Buys=1,Sells=0,EndingShares=n))
    summary=pd.DataFrame(results);summary.to_csv(out/'comparison.csv',index=False);print(summary.to_string(index=False))
    from functools import reduce
    allc=reduce(lambda x,y:x.merge(y,on='Date'),curves)
    allc['BUY_HOLD']=eq.to_numpy();allc.to_csv(out/'equity_curves.csv',index=False)
    try:
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,6))
        for name in ['A','B','C','BUY_HOLD']:ax.plot(pd.to_datetime(allc.Date),100*(allc[name]/a.capital-1),label=name)
        ax.set(title='QQQM 2026 EMA strategies: A / B / C / Buy & Hold',ylabel='Return (%)',xlabel='Date');ax.legend();ax.grid(alpha=.25);fig.autofmt_xdate();fig.tight_layout();fig.savefig(out/'comparison.png',dpi=160);plt.close(fig)
    except ImportError:print('Optional chart: pip install matplotlib')
    print('Saved to:',out.resolve())
if __name__=='__main__':main()
