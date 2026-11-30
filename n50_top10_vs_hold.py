#!/usr/bin/env python3
"""N50 vs buy-and-hold for US large-cap stocks and QQQM. Research only."""
import argparse
from pathlib import Path
import pandas as pd

# SPCX excluded from equal-window comparison: no full 2020-2026 price history.
# LLY and BRK-B included as liquid large-cap substitutes; list fixed as of 2026-11.
SYMBOLS = ['AAPL','NVDA','MSFT','GOOGL','AMZN','META','AVGO','TSLA','LLY','BRK-B','QQQM']

def get_prices(ticker, end):
    import yfinance as yf
    raw = yf.download(ticker, start='2020-01-01',
                      end=(pd.Timestamp(end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),
                      auto_adjust=False, actions=False, progress=False, threads=False)
    if raw.empty: raise ValueError('No price history returned')
    if isinstance(raw.columns,pd.MultiIndex): raw.columns=raw.columns.get_level_values(0)
    if 'Close' not in raw: raise ValueError('Missing Close')
    # Use split-adjusted Close for compatibility with prior QQQM test.
    df=raw[['Close']].rename(columns={'Close':'close'}).copy()
    df.index=pd.to_datetime(df.index).tz_localize(None)
    df=df.dropna().sort_index()
    for n in (20,60,200): df[f'e{n}']=df.close.ewm(span=n,adjust=False).mean()
    return df

def simulate(df, variant, capital, start, end, fee, slip):
    cash=float(capital); shares=0; below_days=0; exited=False
    daily=[]; trades=[]
    for date,r in df.loc[start:end].iterrows():
        p=float(r.close)
        if p<=0: raise ValueError('Invalid price')
        below=p<float(r.e200)
        below_days=below_days+1 if below else 0
        if not below: exited=False
        bull=p>float(r.e200) and float(r.e20)>float(r.e60)
        side='HOLD'; qty=0; rule='NONE'
        if variant=='BUY_HOLD':
            if not daily:
                qty=int((cash+1e-9)//(p*(1+fee+slip)))
                if qty: side='BUY';rule='INITIAL_BUY'
        else:
            if shares>0 and below_days>=3 and not exited:
                exited=True
                qty=int(shares*.5)
                if qty: side='SELL';rule='EMA200_3DAY_KEEP50'
            elif bull:
                qty=int((cash+1e-9)//(p*(1+fee+slip)))
                if qty: side='BUY';rule='BULL_ENTRY_OR_ADD'
        if qty:
            if side=='BUY': cash-=qty*p*(1+fee+slip);shares+=qty
            elif side=='SELL': cash+=qty*p*(1-fee-slip);shares-=qty
            trades.append(dict(Date=date.date().isoformat(),Rule=rule,Side=side,Qty=qty,Price=p))
        equity=cash+shares*p
        daily.append(dict(Date=date.date().isoformat(),Equity=equity,Close=p,Cash=cash,Shares=shares,
                          InvestedPct=100*shares*p/equity if equity else 0))
    if not daily: raise ValueError('No trading days')
    d=pd.DataFrame(daily); e=d.Equity
    summary=dict(FinalEquity=round(float(e.iloc[-1]),2),ReturnPct=round(100*(float(e.iloc[-1])/capital-1),2),
                 MDDPct=round(100*float((e/e.cummax()-1).min()),2),
                 Buys=sum(t['Side']=='BUY' for t in trades),Sells=sum(t['Side']=='SELL' for t in trades),
                 AverageInvestedPct=round(float(d.InvestedPct.mean()),2),EndingShares=shares)
    yearly=[]; prev=capital
    for year,g in d.groupby(pd.to_datetime(d.Date).dt.year):
        val=float(g.Equity.iloc[-1]);yearly.append(dict(Year=int(year),ReturnPct=round(100*(val/prev-1),2)));prev=val
    return summary,d,pd.DataFrame(trades),yearly

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--start',default='2021-08-02');ap.add_argument('--end',default='2026-11-05')
    ap.add_argument('--capital',type=float,default=31476.98)
    ap.add_argument('--fee',type=float,default=.0007);ap.add_argument('--slippage',type=float,default=.0005)
    ap.add_argument('--out',default='n50_top10_results')
    args=ap.parse_args()
    if args.capital<=0 or min(args.fee,args.slippage)<0: ap.error('Invalid capital or fees')
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    rows=[];year_rows=[];failures=[]
    for symbol in SYMBOLS:
        print('Processing',symbol,flush=True)
        try:
            df=get_prices(symbol,args.end)
            if len(df.loc[df.index<pd.Timestamp(args.start)])<200:
                raise ValueError('Insufficient EMA200 warm-up history')
            data={}
            for strategy in ('N50','BUY_HOLD'):
                s,d,t,y=simulate(df,strategy,args.capital,args.start,args.end,args.fee,args.slippage)
                data[strategy]=s
                d.to_csv(out/f'daily_{symbol}_{strategy}.csv',index=False)
                t.to_csv(out/f'trades_{symbol}_{strategy}.csv',index=False)
                for yr in y: year_rows.append(dict(Ticker=symbol,Strategy=strategy,**yr))
            n=data['N50'];h=data['BUY_HOLD']
            rows.append(dict(Ticker=symbol,InitialCapital=args.capital,
                             N50_ReturnPct=n['ReturnPct'],Hold_ReturnPct=h['ReturnPct'],
                             DifferencePctPoints=round(n['ReturnPct']-h['ReturnPct'],2),
                             N50_MDDPct=n['MDDPct'],Hold_MDDPct=h['MDDPct'],
                             N50_FinalEquity=n['FinalEquity'],Hold_FinalEquity=h['FinalEquity'],
                             N50_Buys=n['Buys'],N50_Sells=n['Sells'],
                             N50_AvgInvestedPct=n['AverageInvestedPct']))
        except Exception as exc:
            failures.append(dict(Ticker=symbol,Error=str(exc)))
            print('  ERROR:',exc,flush=True)
    if rows:
        table=pd.DataFrame(rows).sort_values('N50_ReturnPct',ascending=False)
        table.to_csv(out/'comparison.csv',index=False)
        pd.DataFrame(year_rows).to_csv(out/'yearly.csv',index=False)
        print('\n',table.to_string(index=False))
    if failures: pd.DataFrame(failures).to_csv(out/'errors.csv',index=False)
    print('\nSaved to',out.resolve())
    print('Historical selection uses current leaders: survivorship bias. Dividends excluded. Same-close fill assumption; not live executable.')

if __name__=='__main__': main()
