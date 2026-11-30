#!/usr/bin/env python3
"""QQQM Quant Pro v3 — RESEARCH ONLY. No live orders, leverage, borrowing or shorts.
Adjusted OHLC backtest; QQQ warmup proxy only before QQQM inception.
Rules are hypotheses, not validated alpha. Next-session open, no lookahead.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

START='2021-08-02'; END='2026-11-05'; INITIAL=31476.98
VARIANTS=('BUY_HOLD','VOL_CAP','RISK_PULSE','TREND_GUARD','ASYMMETRIC')

def load_data(end):
    import yfinance as yf
    until=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    def fetch(ticker,start):
        f=yf.download(ticker,start=start,end=until,auto_adjust=True,progress=False,threads=False)
        if f.empty: raise RuntimeError(f'{ticker}: no prices downloaded')
        if isinstance(f.columns,pd.MultiIndex): f.columns=f.columns.get_level_values(0)
        f=f[['Open','High','Low','Close']].dropna().astype(float).sort_index()
        f.index=pd.to_datetime(f.index).tz_localize(None)
        if (f<=0).any().any():raise ValueError(f'{ticker}: invalid price')
        return f
    x=fetch('QQQM','2020-10-01');q=fetch('QQQ','2018-01-01')
    first=x.index[0]
    prior=q.loc[q.index<first]
    if prior.empty:raise ValueError('QQQ proxy missing')
    anchor=q.loc[q.index<=first,'Close'].iloc[-1]
    x=pd.concat([prior*(x.Close.iloc[0]/anchor),x]).sort_index()
    c=x.Close
    for n in (20,50,60,200):x[f'sma{n}']=c.rolling(n).mean()
    x['mom252']=c/c.shift(252)-1
    x['vol20']=c.pct_change().rolling(20).std()*np.sqrt(252)
    x['high20prev']=x.High.shift(1).rolling(20).max()
    x['high63prev']=x.High.shift(1).rolling(63).max()
    return x,first

def signal(p,variant):
    c=float(p.Close); ma200=float(p.sma200);ma60=float(p.sma60)
    mom=float(p.mom252)>0;vol=float(p.vol20)
    if variant=='VOL_CAP':
        if c>ma200*1.01: trend=1
        elif c<ma200*.99:trend=-1
        else:trend=0
        w=(1. if mom else .70) if trend==1 else ((.40 if mom else 0.) if trend==-1 else (.70 if mom else .40))
        if vol>.50:w=min(w,.40)
        elif vol>.35:w=min(w,.70)
        return w
    # v3 hypotheses: default fully invested; reduce only on confirmed risk.
    # Signals are based exclusively on the PREVIOUS session's close.
    below200=c<ma200*.99
    below60=c<ma60
    weak_momentum=not mom
    high_vol=vol>.38
    severe_vol=vol>.55
    if variant=='RISK_PULSE':
        # Only de-risk on combined weakness; otherwise remain invested.
        if below200 and weak_momentum: w=0.
        elif below200 and high_vol: w=.35
        elif below200: w=.65
        else: w=1.
    elif variant=='TREND_GUARD':
        # Fast warning needs confirmation from the long trend.
        if below200 and below60: w=0.
        elif below200: w=.50
        elif below60 and severe_vol: w=.65
        else: w=1.
    elif variant=='ASYMMETRIC':
        # Mild defense in normal pullbacks; deep defense only in high risk.
        if below200 and weak_momentum and high_vol: w=0.
        elif below200 and weak_momentum: w=.30
        elif below200: w=.65
        elif below60 and severe_vol: w=.75
        else: w=1.
    else:raise ValueError(variant)
    return float(w)

def simulate(x,start,end,variant,initial,fee,slip,band):
    dates=x.loc[start:end].index
    if len(dates)<2:raise ValueError('Fewer than two trading sessions')
    cash=float(initial);shares=0;daily=[];trades=[]
    for dt in dates:
        i=x.index.get_loc(dt)
        if i<254:raise ValueError('Need at least 254 warmup bars')
        p=x.iloc[i-1];r=x.iloc[i];op=float(r.Open)
        equity_open=cash+shares*op
        actual=shares*op/equity_open if equity_open>0 else 0.
        desired=1. if variant=='BUY_HOLD' else signal(p,variant)
        if not (np.isfinite(desired) and 0<=desired<=1):raise ValueError('Invalid target')
        trade=(not daily) if variant=='BUY_HOLD' else (abs(desired-actual)>=band)
        if trade:
            # Whole shares, cash-only, transaction costs on both sides.
            desired_shares=int(np.floor(equity_open*desired/(op*(1+fee+slip))))
            diff=desired_shares-shares
            if diff>0:
                qty=min(diff,int(np.floor(max(cash,0)/(op*(1+fee+slip)))))
                if qty>0:
                    cash-=qty*op*(1+fee+slip);shares+=qty
                    trades.append((dt.date().isoformat(),'BUY',qty,op,desired))
            elif diff<0:
                qty=min(-diff,shares)
                if qty>0:
                    cash+=qty*op*(1-fee-slip);shares-=qty
                    trades.append((dt.date().isoformat(),'SELL',qty,op,desired))
        if cash< -1e-6 or shares<0:raise AssertionError('Cash-only constraint violated')
        equity=cash+shares*float(r.Close)
        daily.append((dt,equity,cash,shares,shares*float(r.Close)/equity if equity>0 else 0,desired))
    d=pd.DataFrame(daily,columns=['Date','Equity','Cash','Shares','Exposure','Target']).set_index('Date')
    mdd=float((d.Equity/d.Equity.cummax()-1).min()*100)
    summary={'Strategy':variant,'ReturnPct':round((d.Equity.iloc[-1]/initial-1)*100,2),
             'MDDPct':round(mdd,2),'FinalEquity':round(float(d.Equity.iloc[-1]),2),
             'Trades':len(trades),'AvgExposurePct':round(float(d.Exposure.mean()*100),2)}
    annual=[];last=float(initial)
    for year,g in d.groupby(d.index.year):
        ending=float(g.Equity.iloc[-1]);annual.append((variant,int(year),(ending/last-1)*100));last=ending
    t=pd.DataFrame(trades,columns=['Date','Side','Shares','OpenPrice','TargetWeight'])
    return summary,d,t,annual

def period_stats(d,begin,end):
    sub=d.loc[begin:end]
    if sub.empty:return None
    # Segment return uses equity immediately BEFORE the segment start, where available.
    idx=d.index.get_loc(sub.index[0]);base=float(d.Equity.iloc[idx-1]) if idx>0 else float(d.Equity.iloc[0])
    eq=pd.concat([pd.Series([base]),sub.Equity.reset_index(drop=True)],ignore_index=True)
    return (round((float(sub.Equity.iloc[-1])/base-1)*100,2),round(float((eq/eq.cummax()-1).min()*100),2))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--start',default=START);ap.add_argument('--end',default=END)
    ap.add_argument('--capital',type=float,default=INITIAL)
    ap.add_argument('--fee',type=float,default=.0007);ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--rebalance-band',type=float,default=.10)
    ap.add_argument('--out',default='qqqm_quant_pro_v3_results')
    a=ap.parse_args()
    if not(a.capital>0 and 0<=a.fee<.05 and 0<=a.slippage<.05 and 0<a.rebalance_band<=1):raise ValueError('Invalid arguments')
    x,inception=load_data(a.end)
    if pd.Timestamp(a.start)<inception:raise ValueError('Start date precedes actual QQQM trading')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    summaries=[];years=[];segments=[]
    for name in VARIANTS:
        s,d,t,y=simulate(x,a.start,a.end,name,a.capital,a.fee,a.slippage,a.rebalance_band)
        summaries.append(s);years.extend(y)
        d.to_csv(out/f'{name.lower()}_daily.csv',float_format='%.5f')
        t.to_csv(out/f'{name.lower()}_trades.csv',index=False)
        for label,begin,end in [('2021_2023','2021-08-02','2023-12-31'),('2024_2026','2024-01-01','2026-12-31')]:
            z=period_stats(d,begin,end)
            if z:segments.append((name,label,z[0],z[1]))
    r=pd.DataFrame(summaries)
    hold=r.loc[r.Strategy=='BUY_HOLD'].iloc[0]
    r['ExcessPctPoints']=(r.ReturnPct-hold.ReturnPct).round(2)
    r['MDDImprovementPctPoints']=(r.MDDPct-hold.MDDPct).round(2)
    r['BothBetter']=(r.ExcessPctPoints>0)&(r.MDDImprovementPctPoints>0)
    r.to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(years,columns=['Strategy','Year','ReturnPct']).to_csv(out/'yearly.csv',index=False)
    pd.DataFrame(segments,columns=['Strategy','Period','ReturnPct','MDDPct']).to_csv(out/'periods.csv',index=False)
    print(r.to_string(index=False))
    print('\nResults:',out.resolve())
    print('RESEARCH ONLY. No broker connection; no live orders, leverage, shorts or borrowing.')
    print('Adjusted OHLC; proxy warmup; taxes, dividend cash flows, gaps and broker limits not fully modeled.')
    print('All 2021-2026 segments are IN-SAMPLE for strategy design; not independent validation.')
    print('QQQM-specific parameters are UNVALIDATED; avoid selecting solely on backtest winners.')

if __name__=='__main__':main()
