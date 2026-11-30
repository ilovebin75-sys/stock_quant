#!/usr/bin/env python3
"""QQQM A/D/H and buy-hold research backtest. Never submits orders."""
import argparse
from pathlib import Path
import pandas as pd

PERIODS=(5,10,20,30,60,200)

def load_prices(path,end):
    if path:
        df=pd.read_csv(path)
    else:
        import yfinance as yf
        df=yf.download('QQQM',start='2020-10-01',end=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),auto_adjust=False,progress=False)
        if isinstance(df.columns,pd.MultiIndex): df.columns=df.columns.get_level_values(0)
        df=df.reset_index()
    df.columns=[str(c).strip().lower() for c in df.columns]
    if not {'date','close'}.issubset(df.columns): raise ValueError('Need Date,Close columns')
    df['date']=pd.to_datetime(df['date']).dt.tz_localize(None)
    df['close']=pd.to_numeric(df['close'],errors='coerce')
    df=df.dropna(subset=['close']).sort_values('date').drop_duplicates('date').set_index('date')
    df=df.loc[:end]
    if len(df)<201: raise ValueError('At least 201 historical trading days needed')
    for n in PERIODS: df[f'e{n}']=df.close.ewm(span=n,adjust=False).mean()
    return df

def old_signal(r,variant):
    p=r.close;e=lambda n:r[f'e{n}']
    if p>e(200):
        if e(5)>e(10) and p>e(10):return 1,'BUY',4 if variant=='D' else 3
        if e(5)>e(10) and e(20)<p<e(10):return 2,'SELL',.5
        if e(5)<e(10) and e(10)<e(20)<p:return 3,'BUY',3
        if e(60)<p<e(20)<e(10):return 4,'SELL',.5
        if e(5)<e(30)<p<e(20):return 5,'BUY',3
        if e(60)<p<e(30)<e(10)<e(20):return 6,'SELL',.5
    return 0,'HOLD',0

def run(df,variant,capital,start,end,fee,slip):
    cash=float(capital);shares=0;trades=[];daily=[];rejected=0
    data=df.loc[start:end]
    if data.empty:raise ValueError('No prices in test window')
    for date,r in data.iterrows():
        p=float(r.close);rule=0;side='HOLD';qty=0;cost_factor=1+fee+slip
        if variant=='BUY_HOLD':
            if not daily:rule=99;side='BUY';qty=int(cash//(p*cost_factor))
        elif variant in ('A','D'):
            rule,side,amount=old_signal(r,variant)
            if side=='BUY':
                qty=int(amount)
                if cash+1e-8<qty*p*cost_factor:rejected+=1;qty=0
            elif side=='SELL':qty=int(shares*amount)
        else:
            # H priorities: EMA200 full exit > EMA60 half exit > EMA5/10 10% exit
            # > initial entry with 50% of current cash > 10% of remaining cash add.
            # Rules are evaluated at each daily close, maximum one order per day.
            if p<r.e200 and shares>0:rule=10;side='SELL';qty=shares
            elif p<r.e60 and shares>0:rule=9;side='SELL';qty=int(shares*.5)
            elif r.e5<r.e10 and shares>0:rule=2;side='SELL';qty=int(shares*.1)
            elif p>r.e200 and r.e20>r.e60:
                if shares==0:
                    rule=1;side='BUY';qty=int((cash*.5)//(p*cost_factor))
                elif r.e5>r.e10 and p>r.e20:
                    rule=3;side='BUY';qty=int((cash*.1)//(p*cost_factor))
        if qty>0:
            if side=='BUY':
                cost=qty*p*cost_factor
                if cost>cash+1e-8:rejected+=1;qty=0
                else:cash-=cost;shares+=qty
            else:
                cash+=qty*p*(1-fee-slip);shares-=qty
            if qty>0:trades.append(dict(Date=date.date().isoformat(),Rule=rule,Side=side,Qty=qty,Close=p,SharesAfter=shares,CashAfter=round(cash,4)))
        daily.append(dict(Date=date.date().isoformat(),Close=p,Equity=cash+shares*p,Cash=cash,Shares=shares,Rule=rule,Executed=int(qty>0)))
    d=pd.DataFrame(daily);eq=d.Equity
    s=dict(Strategy=variant,InitialCapital=capital,FinalEquity=round(float(eq.iloc[-1]),2),PnL=round(float(eq.iloc[-1]-capital),2),ReturnPct=round(float(100*(eq.iloc[-1]/capital-1)),2),MDDPct=round(float(100*(eq/eq.cummax()-1).min()),2),Buys=sum(t['Side']=='BUY' for t in trades),Sells=sum(t['Side']=='SELL' for t in trades),RejectedBuys=rejected,EndingShares=shares,EndingCash=round(cash,2))
    prev=capital;yearly=[]
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        val=float(g.Equity.iloc[-1]);yearly.append(dict(Strategy=variant,Year=year,StartEquity=round(prev,2),EndEquity=round(val,2),YearReturnPct=round(100*(val/prev-1),2)));prev=val
    return d,pd.DataFrame(trades,columns=['Date','Rule','Side','Qty','Close','SharesAfter','CashAfter']),s,yearly

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--csv',help='Historical QQQM CSV with Date and Close columns')
    ap.add_argument('--start',default='2021-08-02');ap.add_argument('--end',default='2026-11-05')
    ap.add_argument('--capital',type=float,default=31476.98)
    ap.add_argument('--fee',type=float,default=.0007);ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--out',default='qqqm_ema_h_results');a=ap.parse_args()
    df=load_prices(a.csv,a.end)
    if len(df.loc[df.index<pd.Timestamp(a.start)])<200:raise ValueError('Need at least 200 prior trading days to warm up EMA200')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    sums=[];years=[];curves=None
    for name in ('A','D','H','BUY_HOLD'):
        d,t,s,y=run(df,name,a.capital,a.start,a.end,a.fee,a.slippage)
        sums.append(s);years.extend(y)
        d.to_csv(out/f'daily_{name}.csv',index=False)
        t.to_csv(out/f'trades_{name}.csv',index=False)
        curve=d[['Date','Equity']].rename(columns={'Equity':name})
        curves=curve if curves is None else curves.merge(curve,on='Date')
    pd.DataFrame(sums).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(years).to_csv(out/'yearly.csv',index=False)
    curves.to_csv(out/'equity_curves.csv',index=False)
    try:
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,6))
        for name in ('A','D','H','BUY_HOLD'):
            ax.plot(pd.to_datetime(curves.Date),100*(curves[name]/a.capital-1),label=name)
        ax.set(title='QQQM A / D / H / Buy & Hold',ylabel='Cumulative return (%)',xlabel='Date')
        ax.legend();ax.grid(alpha=.25);fig.tight_layout();fig.savefig(out/'comparison.png',dpi=160);plt.close(fig)
    except ImportError:print('matplotlib unavailable; skipped chart')
    print(pd.DataFrame(sums).to_string(index=False))
    print('\nSaved to:',out.resolve())

if __name__=='__main__':main()
