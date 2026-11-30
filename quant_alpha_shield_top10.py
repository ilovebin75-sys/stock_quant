#!/usr/bin/env python3
"""Research-only unlevered ALPHA_SHIELD variants vs buy-and-hold.
Signals based on previous close; orders next open; integer shares, no borrowing.
No broker connection or order execution. Rules are hypotheses, not validated alpha.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

TICKERS=['NVDA','AVGO','AAPL','MSFT','GOOGL','AMZN','META','TSLA','LLY','BRK-B','QQQM']
VARIANTS=['SHIELD_BALANCED','SHIELD_FAST','SHIELD_SLOW','BUY_HOLD']

def load_prices(ticker,end):
    import yfinance as yf
    end_exclusive=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    x=yf.download(ticker,start='2019-01-01',end=end_exclusive,auto_adjust=True,progress=False,threads=False)
    if x.empty: raise ValueError('No downloaded prices')
    if isinstance(x.columns,pd.MultiIndex):x.columns=x.columns.get_level_values(0)
    x=x[['Open','High','Low','Close']].dropna().astype(float).sort_index()
    x.index=pd.to_datetime(x.index).tz_localize(None)
    if (x<=0).any().any():raise ValueError('Nonpositive OHLC')
    c=x.Close
    for n in (20,50,100,200):x[f'ema{n}']=c.ewm(span=n,adjust=False).mean()
    x['high63']=x.High.shift(1).rolling(63).max()
    x['high126']=x.High.shift(1).rolling(126).max()
    x['low20']=x.Low.shift(1).rolling(20).min()
    x['ret']=c.pct_change()
    x['vol20']=x['ret'].rolling(20).std()*np.sqrt(252)
    tr=pd.concat([x.High-x.Low,(x.High-c.shift()).abs(),(x.Low-c.shift()).abs()],axis=1).max(axis=1)
    x['atr20']=tr.rolling(20).mean()
    x['rsi14']=100-100/(1+(c.diff().clip(lower=0).ewm(alpha=1/14,adjust=False).mean()/(-c.diff().clip(upper=0)).ewm(alpha=1/14,adjust=False).mean().replace(0,np.nan)))
    return x

def simulate(df,kind,start,end,capital,fee,slip):
    dates=df.index[(df.index>=pd.Timestamp(start))&(df.index<=pd.Timestamp(end))]
    if len(dates)==0:raise ValueError('No test dates')
    if df.index.get_loc(dates[0])<252:raise ValueError('Insufficient warmup')
    cash=float(capital);shares=0; state='FLAT'; peak=0.;cooldown=0
    daily=[];trades=[];previous_target=None
    # The three variants differ in trend persistence, exit tolerance, and reentry cooldown.
    params={
        'SHIELD_BALANCED':dict(exit_days=3,trail=0.18,cooldown=5,entry_days=2),
        'SHIELD_FAST':dict(exit_days=2,trail=0.14,cooldown=3,entry_days=2),
        'SHIELD_SLOW':dict(exit_days=5,trail=0.23,cooldown=8,entry_days=3),
    }
    p=params.get(kind)
    below=0;above=0
    for dt in dates:
        i=df.index.get_loc(dt);prev=df.iloc[i-1];row=df.iloc[i]
        op=float(row.Open);cl=float(row.Close)
        if kind=='BUY_HOLD':target=1.0
        else:
            # Signals always from prior close; no same-day close lookahead.
            trend=prev.Close>prev.ema200 and prev.ema50>prev.ema200
            recovery=prev.Close>prev.ema50 and prev.ema20>prev.ema50
            breakout=prev.Close>prev.high63 and prev.Close>prev.ema200
            # Previous close to date; price series includes the last close at most.
            prev_close=df.Close.iloc[i-1]
            below=below+1 if prev_close<prev.ema200 else 0
            above=above+1 if prev_close>prev.ema200 else 0
            if shares>0:
                peak=max(peak,prev_close)
            # Trailing stop is evaluated on prior close; it can only execute next open.
            trail_hit=(shares>0 and peak>0 and prev_close<peak*(1-p['trail']))
            exit_hit=shares>0 and (below>=p['exit_days'] or trail_hit)
            if exit_hit:
                state='FLAT';cooldown=p['cooldown'];peak=0.
            elif cooldown>0:
                cooldown-=1
            # Entry requires either trend + recovery or price breakout + positive intermediate trend.
            entry=above>=p['entry_days'] and (trend and recovery or breakout and prev.ema20>prev.ema50)
            if state=='FLAT' and cooldown==0 and entry:
                state='LONG';peak=prev_close
            target=1.0 if state=='LONG' else 0.0
        # Only trade when regime changes; no unnecessary monthly churn.
        if kind=='BUY_HOLD':should_trade=not daily
        else:should_trade=(not daily or target!=previous_target)
        if should_trade:
            equity_open=cash+shares*op
            if target==0:desired=0
            else:desired=max(0,int((equity_open*target)/(op*(1+fee+slip))))
            delta=desired-shares
            if delta>0:
                affordable=max(0,int(cash/(op*(1+fee+slip))))
                delta=min(delta,affordable)
                cash-=delta*op*(1+fee+slip);shares+=delta
            elif delta<0:
                cash+=(-delta)*op*(1-fee-slip);shares+=delta
            if delta:
                trades.append({'Date':dt.date().isoformat(),'Side':'BUY' if delta>0 else 'SELL',
                               'Qty':abs(delta),'Open':op,'TargetExposure':target})
        if cash < -1e-7 or shares<0:raise AssertionError('Leverage or shorting detected')
        eq=cash+shares*cl
        daily.append({'Date':dt.date().isoformat(),'Equity':eq,'Cash':cash,'Shares':shares,
                      'Close':cl,'ExposurePct':100*shares*cl/eq if eq>0 else np.nan})
        previous_target=target
    d=pd.DataFrame(daily);t=pd.DataFrame(trades,columns=['Date','Side','Qty','Open','TargetExposure'])
    e=d.Equity; mdd=100*(e/e.cummax()-1).min()
    yr=[];base=capital
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        endeq=float(g.Equity.iloc[-1]);yr.append({'Year':int(year),'ReturnPct':round(100*(endeq/base-1),2)});base=endeq
    stats={'ReturnPct':round(100*(e.iloc[-1]/capital-1),2),'MDDPct':round(float(mdd),2),
           'FinalEquity':round(float(e.iloc[-1]),2),'Trades':len(t),
           'AvgExposurePct':round(float(d.ExposurePct.mean()),2)}
    return stats,d,t,yr

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start',default='2021-08-02');parser.add_argument('--end',default='2026-11-05')
    parser.add_argument('--capital',type=float,default=31476.98)
    parser.add_argument('--fee',type=float,default=0.0007)
    parser.add_argument('--slippage',type=float,default=0.0005)
    parser.add_argument('--out',default='alpha_shield_results')
    args=parser.parse_args()
    if args.capital<=0 or args.fee<0 or args.slippage<0:parser.error('Invalid inputs')
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    rows=[];yearly=[];errors=[]
    for ticker in TICKERS:
        try:
            x=load_prices(ticker,args.end);stats={}
            for strategy in VARIANTS:
                s,d,t,y=simulate(x,strategy,args.start,args.end,args.capital,args.fee,args.slippage)
                stats[strategy]=s
                d.to_csv(out/f'daily_{ticker}_{strategy}.csv',index=False)
                t.to_csv(out/f'trades_{ticker}_{strategy}.csv',index=False)
                yearly.extend([{'Ticker':ticker,'Strategy':strategy,**r} for r in y])
            h=stats['BUY_HOLD']
            for name in VARIANTS[:-1]:
                s=stats[name]
                rows.append({'Ticker':ticker,'Strategy':name,'ReturnPct':s['ReturnPct'],
                             'HoldReturnPct':h['ReturnPct'],
                             'ExcessPctPoints':round(s['ReturnPct']-h['ReturnPct'],2),
                             'MDDPct':s['MDDPct'],'HoldMDDPct':h['MDDPct'],
                             'MDDImprovementPctPoints':round(s['MDDPct']-h['MDDPct'],2),
                             'BothBetter':s['ReturnPct']>h['ReturnPct'] and s['MDDPct']>h['MDDPct'],
                             'FinalEquity':s['FinalEquity'],'HoldFinalEquity':h['FinalEquity'],
                             'Trades':s['Trades'],'AvgExposurePct':s['AvgExposurePct']})
            print(f'{ticker:6} HOLD {h["ReturnPct"]:+8.2f}% MDD {h["MDDPct"]:7.2f}% | '+
                  ' | '.join(f'{k.replace("SHIELD_","")} {stats[k]["ReturnPct"]:+8.2f}% MDD {stats[k]["MDDPct"]:7.2f}%'
                           for k in VARIANTS[:-1]),flush=True)
        except Exception as ex:
            errors.append({'Ticker':ticker,'Error':str(ex)});print(f'{ticker}: ERROR {ex}',flush=True)
    pd.DataFrame(rows).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(yearly).to_csv(out/'yearly.csv',index=False)
    pd.DataFrame(errors,columns=['Ticker','Error']).to_csv(out/'errors.csv',index=False)
    if rows:
        z=pd.DataFrame(rows)
        print('\nNumber of stocks beating hold on BOTH return and MDD:')
        print(z.groupby('Strategy').BothBetter.sum().to_string())
    print('\nSaved to:',out.resolve())
    print('RESEARCH ONLY. No leverage, no borrowing, no shorts, no live orders.')
    print('Adjusted OHLC used; same universe has survivorship bias. Parameters are unvalidated.')
    print('Gap risk, taxes, dividends cash accounting and brokerage constraints not fully modeled.')

if __name__=='__main__':main()
