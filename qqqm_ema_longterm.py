#!/usr/bin/env python3
"""QQQM EMA A/D vs buy-and-hold; research-only, no brokerage connections."""
import argparse
from pathlib import Path
import pandas as pd

PERIODS = (5, 10, 20, 30, 60, 200)

def load_prices(csv, end):
    if csv:
        df = pd.read_csv(csv)
    else:
        import yfinance as yf
        df = yf.download('QQQM', start='2020-10-01', end=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'), auto_adjust=False, progress=False)
        if isinstance(df.columns, pd.MultiIndex): df.columns = df.columns.get_level_values(0)
        df = df.reset_index()
    df.columns = [str(x).strip().lower() for x in df.columns]
    if not {'date','close'}.issubset(df.columns): raise ValueError('CSV must have Date and Close columns')
    df['date'] = pd.to_datetime(df['date']).dt.tz_localize(None)
    df['close'] = pd.to_numeric(df['close'], errors='coerce')
    df = df.dropna(subset=['close']).sort_values('date').drop_duplicates('date').set_index('date')
    if len(df) < 201: raise ValueError('Need at least 201 historical trading days')
    for n in PERIODS: df[f'e{n}'] = df.close.ewm(span=n, adjust=False).mean()
    return df

def signal(r, variant):
    p = r.close
    e = lambda n: r[f'e{n}']
    if p > e(200):
        if e(5)>e(10) and p>e(10): return 1,'BUY',4 if variant=='D' else 3
        if e(5)>e(10) and e(20)<p<e(10): return 2,'SELL',.5
        if e(5)<e(10) and e(10)<e(20)<p: return 3,'BUY',3
        if e(60)<p<e(20)<e(10): return 4,'SELL',.5
        if e(5)<e(30)<p<e(20): return 5,'BUY',3
        if e(60)<p<e(30)<e(10)<e(20): return 6,'SELL',.5
    return 0,'HOLD',0

def run(df, variant, capital, start, end, fee, slip):
    cash=float(capital); shares=0; trades=[]; daily=[]; rejected=0
    data=df.loc[start:end]
    if data.empty: raise ValueError('No data in selected date range')
    for date,r in data.iterrows():
        price=float(r.close); rule=0; side='HOLD'; qty=0
        if variant=='BUY_HOLD':
            if not daily:
                side='BUY'; qty=int(cash//(price*(1+fee+slip)))
        else:
            rule,side,amount=signal(r,variant)
            if side=='BUY':
                qty=int(amount)
                if cash+1e-8 < qty*price*(1+fee+slip):
                    rejected+=1;qty=0
            elif side=='SELL': qty=int(shares*amount)
        if qty>0:
            if side=='BUY':
                cost=qty*price*(1+fee+slip);cash-=cost;shares+=qty
            else:
                cost=qty*price*(1-fee-slip);cash+=cost;shares-=qty
            trades.append(dict(Date=date.date().isoformat(),Rule=rule,Side=side,Qty=qty,Close=price,SharesAfter=shares,CashAfter=cash))
        daily.append(dict(Date=date.date().isoformat(),Close=price,Equity=cash+shares*price,Cash=cash,Shares=shares,Rule=rule,Executed=int(qty>0)))
    d=pd.DataFrame(daily);eq=d.Equity
    summary=dict(Strategy=variant,InitialCapital=capital,FinalEquity=round(float(eq.iloc[-1]),2),PnL=round(float(eq.iloc[-1]-capital),2),ReturnPct=round(float(100*(eq.iloc[-1]/capital-1)),2),MDDPct=round(float(100*(eq/eq.cummax()-1).min()),2),Buys=sum(t['Side']=='BUY' for t in trades),Sells=sum(t['Side']=='SELL' for t in trades),RejectedBuys=rejected,EndingShares=shares)
    d['Year']=pd.to_datetime(d.Date).dt.year
    yearly=[]
    prev=capital
    for year,g in d.groupby('Year'):
        end_value=float(g.Equity.iloc[-1]);yearly.append(dict(Strategy=variant,Year=year,StartEquity=round(prev,2),EndEquity=round(end_value,2),YearReturnPct=round(100*(end_value/prev-1),2)));prev=end_value
    return d,pd.DataFrame(trades,columns=['Date','Rule','Side','Qty','Close','SharesAfter','CashAfter']),summary,yearly

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--csv',help='Historical QQQM CSV with Date,Close; if omitted downloads from Yahoo Finance')
    ap.add_argument('--start',default='2021-08-02',help='Default allows ~200 pre-test trading days for EMA200 warmup')
    ap.add_argument('--end',default='2026-11-05')
    ap.add_argument('--capital',type=float,default=31476.98)
    ap.add_argument('--fee',type=float,default=.0007)
    ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--out',default='qqqm_ema_longterm_results')
    a=ap.parse_args()
    df=load_prices(a.csv,a.end)
    prior=df.loc[df.index<pd.Timestamp(a.start)]
    if len(prior)<200: raise ValueError(f'EMA200 warmup insufficient: {len(prior)} days; choose a later --start date or provide earlier history')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    sums=[];annual=[];curves=None
    for variant in ('A','D','BUY_HOLD'):
        d,t,s,y=run(df,variant,a.capital,a.start,a.end,a.fee,a.slippage)
        sums.append(s);annual.extend(y)
        d.to_csv(out/f'daily_{variant}.csv',index=False)
        t.to_csv(out/f'trades_{variant}.csv',index=False)
        c=d[['Date','Equity']].rename(columns={'Equity':variant})
        curves=c if curves is None else curves.merge(c,on='Date')
    pd.DataFrame(sums).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(annual).to_csv(out/'yearly.csv',index=False)
    curves.to_csv(out/'equity_curves.csv',index=False)
    try:
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,6))
        for name in ('A','D','BUY_HOLD'):
            ax.plot(pd.to_datetime(curves.Date),100*(curves[name]/a.capital-1),label=name)
        ax.set(xlabel='Date',ylabel='Return (%)',title='QQQM EMA A / D vs Buy & Hold (fees and slippage included)')
        ax.grid(alpha=.3);ax.legend();fig.autofmt_xdate();fig.tight_layout();fig.savefig(out/'comparison.png',dpi=160);plt.close(fig)
    except ImportError: print('Chart skipped: install matplotlib')
    print(pd.DataFrame(sums).to_string(index=False));print('\nAnnual returns:');print(pd.DataFrame(annual).to_string(index=False));print('\nSaved to:',out.resolve())
    print('NOTE: signal uses same-day close and assumes same-close execution; optimistic execution assumption.')
if __name__=='__main__': main()
