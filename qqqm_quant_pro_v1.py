#!/usr/bin/env python3
"""QQQM Quant Pro v1: research-only, unlevered, next-open backtest.
Not a broker integration. No live orders, leverage, borrowing, or shorts.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

START='2021-08-02'; END='2026-11-05'; INITIAL=31476.98

def data(end):
    import yfinance as yf
    until=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    x=yf.download('QQQM',start='2020-10-01',end=until,auto_adjust=True,progress=False,threads=False)
    if x.empty: raise RuntimeError('QQQM price download returned no rows')
    if isinstance(x.columns,pd.MultiIndex):x.columns=x.columns.get_level_values(0)
    x=x[['Open','High','Low','Close']].dropna().astype(float).sort_index()
    x.index=pd.to_datetime(x.index).tz_localize(None)
    if (x<=0).any().any(): raise ValueError('Invalid OHLC values')
    # QQQM began trading in Oct 2020. Use scaled QQQ as a PRE-INCEPTION
    # warmup proxy ONLY, never as QQQM execution prices.
    q=yf.download('QQQ',start='2019-01-01',end=until,auto_adjust=True,progress=False,threads=False)
    if isinstance(q.columns,pd.MultiIndex):q.columns=q.columns.get_level_values(0)
    q=q[['Open','High','Low','Close']].dropna().astype(float).sort_index()
    q.index=pd.to_datetime(q.index).tz_localize(None)
    first=x.index[0]
    if q.loc[q.index<first].empty:raise ValueError('Missing QQQ proxy warmup')
    anchor=q.loc[q.index<=first,'Close'].iloc[-1]
    scale=float(x.Close.iloc[0]/anchor)
    warm=q.loc[q.index<first]*scale
    x=pd.concat([warm,x]).sort_index()
    c=x.Close
    x['sma200']=c.rolling(200).mean()
    x['mom252']=c/c.shift(252)-1
    x['vol20']=c.pct_change().rolling(20).std()*np.sqrt(252)
    return x

def target(prev,variant):
    # Regime filter: 200d trend + 252d absolute momentum.
    # Price buffer prevents repeated threshold crossings.
    buffer={'BASE':0.,'BUFFER':0.01,'VOL_CAP':0.01}[variant]
    if prev.Close>prev.sma200*(1+buffer): trend=1
    elif prev.Close<prev.sma200*(1-buffer):trend=-1
    else:trend=0
    mom=prev.mom252>0
    if trend==1: w=1.0 if mom else .70
    elif trend==-1: w=.40 if mom else 0.
    else:w=.70 if mom else .40
    if variant=='VOL_CAP':
        if prev.vol20>.50:w=min(w,.40)
        elif prev.vol20>.35:w=min(w,.70)
    return w

def simulate(x,start,end,variant,initial,fee,slip,band):
    dates=x.loc[start:end].index
    if len(dates)<2:raise ValueError('No test dates')
    cash=float(initial);shares=0;trades=[];daily=[]
    for dt in dates:
        i=x.index.get_loc(dt)
        if i<253:raise ValueError('Need 253 prior trading sessions for signals')
        prev=x.iloc[i-1];row=x.iloc[i]; op=float(row.Open)
        equity_open=cash+shares*op
        actual=(shares*op/equity_open) if equity_open>0 else 0
        desired_weight=1. if variant=='BUY_HOLD' else target(prev,variant)
        if variant=='BUY_HOLD':do_trade=(len(daily)==0)
        else:do_trade=abs(desired_weight-actual)>=band
        if do_trade:
            desired=int(np.floor(equity_open*desired_weight/(op*(1+fee+slip))))
            diff=desired-shares
            if diff>0:
                qty=min(diff,int(np.floor((cash+1e-9)/(op*(1+fee+slip)))))
                if qty>0:
                    cash-=qty*op*(1+fee+slip);shares+=qty
                    trades.append([dt.date().isoformat(),'BUY',qty,op,desired_weight])
            elif diff<0:
                qty=min(-diff,shares)
                if qty>0:
                    cash+=qty*op*(1-fee-slip);shares-=qty
                    trades.append([dt.date().isoformat(),'SELL',qty,op,desired_weight])
        equity=cash+shares*float(row.Close)
        daily.append([dt,equity,cash,shares,shares*float(row.Close)/equity if equity else 0,desired_weight])
    d=pd.DataFrame(daily,columns=['Date','Equity','Cash','Shares','Exposure','Target']).set_index('Date')
    high=d.Equity.cummax()
    mdd=(d.Equity/high-1).min()*100
    final=float(d.Equity.iloc[-1]); ret=(final/initial-1)*100
    annual=[]
    previous=float(initial)
    for year,grp in d.groupby(d.index.year):
        ending=float(grp.Equity.iloc[-1]);annual.append([variant,int(year),(ending/previous-1)*100]);previous=ending
    return dict(Strategy=variant,ReturnPct=round(ret,2),MDDPct=round(mdd,2),FinalEquity=round(final,2),Trades=len(trades),AvgExposurePct=round(d.Exposure.mean()*100,2)),d,pd.DataFrame(trades,columns=['Date','Side','Shares','OpenPrice','TargetWeight']),annual

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--start',default=START);ap.add_argument('--end',default=END)
    ap.add_argument('--capital',type=float,default=INITIAL)
    ap.add_argument('--fee',type=float,default=.0007)
    ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--rebalance-band',type=float,default=.10)
    ap.add_argument('--out',default='qqqm_quant_pro_results')
    a=ap.parse_args()
    if not (0<a.capital and 0<=a.fee<.05 and 0<=a.slippage<.05 and 0<a.rebalance_band<=1):raise ValueError('Invalid parameters')
    x=data(a.end);out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    summary=[];years=[]
    for variant in ['BUY_HOLD','BASE','BUFFER','VOL_CAP']:
        s,d,t,y=simulate(x,a.start,a.end,variant,a.capital,a.fee,a.slippage,a.rebalance_band)
        summary.append(s);years.extend(y)
        d.to_csv(out/f'{variant.lower()}_daily.csv',float_format='%.5f')
        t.to_csv(out/f'{variant.lower()}_trades.csv',index=False)
    r=pd.DataFrame(summary)
    hold=r.loc[r.Strategy=='BUY_HOLD'].iloc[0]
    r['ExcessPctPoints']=(r.ReturnPct-hold.ReturnPct).round(2)
    r['MDDImprovementPctPoints']=(r.MDDPct-hold.MDDPct).round(2)
    r['BothBetter']=(r.ExcessPctPoints>0)&(r.MDDImprovementPctPoints>0)
    r.to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(years,columns=['Strategy','Year','ReturnPct']).to_csv(out/'yearly.csv',index=False)
    print(r.to_string(index=False));print('\nSaved to',out.resolve())
    print('RESEARCH ONLY: No brokerage connection, no orders, no leverage.')
    print('QQQ scaled proxy before QQQM inception for indicator warmup only.')
    print('Adjusted prices; dividends cash accounting, taxes, gap constraints not fully modeled.')
    print('All variants unvalidated. Compare with hold; use independent out-of-sample tests.')
if __name__=='__main__':main()
