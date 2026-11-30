#!/usr/bin/env python3
"""Research-only: CORE_TURBO_DEFENSE vs original CORE_TURBO vs buy-and-hold.
Signals at previous close; orders at NEXT open. No broker connection.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

TICKERS = ['NVDA','AVGO','AAPL','MSFT','GOOGL','AMZN','META','TSLA','LLY','BRK-B','QQQM']

def prices(ticker, end):
    import yfinance as yf
    x = yf.download(ticker, start='2020-01-01', end=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),
                    auto_adjust=False, progress=False, threads=False)
    if x.empty: raise ValueError('No data downloaded')
    if isinstance(x.columns,pd.MultiIndex): x.columns=x.columns.get_level_values(0)
    x=x[['Open','Close']].dropna().astype(float).sort_index()
    x.index=pd.to_datetime(x.index).tz_localize(None)
    if (x<=0).any().any(): raise ValueError('Invalid prices')
    x['ema50']=x.Close.ewm(span=50,adjust=False).mean()
    x['ema200']=x.Close.ewm(span=200,adjust=False).mean()
    return x

def run(df, strategy, start, end, capital, fee, slip, apr, leverage):
    # Daily borrowing interest; all trades use the current day's open based on PRIOR day's close.
    sub=df.loc[:end].copy()
    indices=np.flatnonzero(sub.index>=pd.Timestamp(start))
    if not len(indices): raise ValueError('No test days')
    if indices[0]<200: raise ValueError('Need >=200 days warmup')
    cash=float(capital); shares=0; daily=[]; trades=[]
    previous_target=None; previous_month=None
    for i in indices:
        dt=sub.index[i]; row=sub.iloc[i]; prev=sub.iloc[i-1]
        open_p=float(row.Open); close_p=float(row.Close)
        # interest on borrowed USD (negative cash); use trading-day convention 252.
        if cash<0: cash-=(-cash)*apr/252.0
        bull=(prev.Close>prev.ema200) and (prev.ema50>prev.ema200)
        if strategy=='CORE_TURBO_DEFENSE':
            ratio=float(prev.Close/prev.ema200)
            if ratio < 0.90: target=0.0
            elif ratio < 0.95: target=0.25
            elif ratio < 1.0: target=0.50
            elif bull: target=leverage
            else: target=1.0
        elif strategy=='CORE_TURBO': target=leverage if bull else 1.0
        else: target=1.0
        month=(dt.year,dt.month)
        # Monthly rebalancing plus immediate regime change. Benchmark buys once.
        do_trade=(not daily) or (strategy!='BUY_HOLD' and (month!=previous_month or target!=previous_target))
        if do_trade:
            equity_at_open=cash+shares*open_p
            if equity_at_open<=0: raise ValueError('Equity depleted')
            desired=int(max(0,equity_at_open*target)/(open_p*(1+fee+slip)))
            delta=desired-shares
            if delta>0:
                # Synthetic leverage; margin constraints are not enforced.
                cost=delta*open_p*(1+fee+slip)
                cash-=cost;shares+=delta
            elif delta<0:
                proceeds=(-delta)*open_p*(1-fee-slip)
                cash+=proceeds;shares+=delta
            if delta:
                trades.append({'Date':dt.date().isoformat(),'Side':'BUY' if delta>0 else 'SELL',
                               'Qty':abs(delta),'Open':open_p,'TargetLeverage':target,
                               'CashAfter':round(cash,2)})
        equity=cash+shares*close_p
        daily.append({'Date':dt.date().isoformat(),'Equity':equity,'Cash':cash,'Shares':shares,
                      'Close':close_p,'TargetLeverage':target,'ExposurePct':100*shares*close_p/equity if equity>0 else np.nan})
        previous_target=target;previous_month=month
    d=pd.DataFrame(daily); t=pd.DataFrame(trades)
    e=d.Equity.astype(float)
    if (e<=0).any(): raise ValueError('Bankruptcy / equity <= 0')
    mdd=float((e/e.cummax()-1).min()*100)
    yearly=[];base=capital
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        endeq=float(g.Equity.iloc[-1]);yearly.append({'Year':year,'ReturnPct':round(100*(endeq/base-1),2)});base=endeq
    summary={'ReturnPct':round(100*(float(e.iloc[-1])/capital-1),2),
             'MDDPct':round(mdd,2),'FinalEquity':round(float(e.iloc[-1]),2),
             'Trades':len(trades),'AvgExposurePct':round(float(d.ExposurePct.mean()),2),
             'EndingCash':round(cash,2)}
    return summary,d,t,yearly

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--start',default='2021-08-02');p.add_argument('--end',default='2026-11-05')
    p.add_argument('--capital',type=float,default=31476.98)
    p.add_argument('--leverage',type=float,default=1.5,help='Bull regime target exposure; 1.5 = 150%%')
    p.add_argument('--borrow-apr',type=float,default=0.06,help='Annual borrowing interest, 0.06=6%%')
    p.add_argument('--fee',type=float,default=0.0007)
    p.add_argument('--slippage',type=float,default=0.0005)
    p.add_argument('--out',default='core_turbo_defense_results')
    a=p.parse_args()
    if a.capital<=0 or not 1<=a.leverage<=2 or min(a.borrow_apr,a.fee,a.slippage)<0:
        p.error('Invalid parameter')
    out=Path(a.out);out.mkdir(exist_ok=True,parents=True)
    results=[];year_rows=[];errors=[]
    for ticker in TICKERS:
        try:
            df=prices(ticker,a.end)
            stats={}
            for strategy in ('CORE_TURBO_DEFENSE','CORE_TURBO','BUY_HOLD'):
                s,d,t,y=run(df,strategy,a.start,a.end,a.capital,a.fee,a.slippage,a.borrow_apr,a.leverage)
                stats[strategy]=s
                d.to_csv(out/f'daily_{ticker}_{strategy}.csv',index=False)
                t.to_csv(out/f'trades_{ticker}_{strategy}.csv',index=False)
                for v in y:year_rows.append({'Ticker':ticker,'Strategy':strategy,**v})
            n,b,h=stats['CORE_TURBO_DEFENSE'],stats['CORE_TURBO'],stats['BUY_HOLD']
            results.append({'Ticker':ticker,
                            'DefenseReturnPct':n['ReturnPct'],'TurboReturnPct':b['ReturnPct'],'HoldReturnPct':h['ReturnPct'],
                            'DefenseExcessPctPoints':round(n['ReturnPct']-h['ReturnPct'],2),
                            'DefenseMDDPct':n['MDDPct'],'TurboMDDPct':b['MDDPct'],'HoldMDDPct':h['MDDPct'],
                            'MDDImprovementVsHoldPctPoints':round(n['MDDPct']-h['MDDPct'],2),
                            'DefenseFinalEquity':n['FinalEquity'],'TurboFinalEquity':b['FinalEquity'],'HoldFinalEquity':h['FinalEquity'],
                            'DefenseTrades':n['Trades'],'DefenseAvgExposurePct':n['AvgExposurePct']})
            print(f'{ticker:6} Defense {n["ReturnPct"]:+8.2f}%  Turbo {b["ReturnPct"]:+8.2f}%  Hold {h["ReturnPct"]:+8.2f}%  Defense MDD {n["MDDPct"]:+7.2f}% Hold MDD {h["MDDPct"]:+7.2f}%',flush=True)
        except Exception as exc:
            errors.append({'Ticker':ticker,'Error':str(exc)})
            print(f'{ticker}: ERROR {exc}',flush=True)
    pd.DataFrame(results).sort_values('DefenseExcessPctPoints',ascending=False).to_csv(out/'comparison.csv',index=False)
    pd.DataFrame(year_rows).to_csv(out/'yearly.csv',index=False)
    pd.DataFrame(errors,columns=['Ticker','Error']).to_csv(out/'errors.csv',index=False)
    print('\nResults:',out.resolve())
    print('WARNING: Borrowing and leverage are simulated. Margin calls, dividends, taxes, borrow rate variation and broker constraints are not fully modeled. A lower MDD is NOT guaranteed.')
    print('No orders are submitted. Current top-company sample is subject to survivorship bias.')
if __name__=='__main__':main()
