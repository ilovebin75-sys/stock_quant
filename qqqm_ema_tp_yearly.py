#!/usr/bin/env python3
"""Compare QQQM TP25 cycle25 baseline vs EMA-conditioned partial TP by calendar year.
BACKTEST ONLY. No brokerage connection or live orders.
Requires qqqm_cycle_end_25to50_cashflow.py, pandas, numpy, yfinance.
"""
import argparse
import math
from pathlib import Path
import pandas as pd
from qqqm_cycle_end_25to50_cashflow import prices, simulate, matched_hold, FEE, SLIP


def simulate_ema(df, initial=31476.98, tp=.25, cycle_end_pct=.25, cycle_days=40):
    cash, shares, basis, cycle_day, cycle = float(initial), 0, 0., 0, 1
    extra_total, tp_events, bull_tp_events, cycle_sales = 0., 0, 0, 0
    daily, trades, deposits = [], [], []
    prev_equity, twr_factor, peak = float(initial), 1., 1.
    # Precomputed using prices available at or BEFORE the previous close.
    prev_close = df['ClosePrev']
    prev_ema20 = df['EMA20Prev']
    prev_ema60 = df['EMA60Prev']
    for date, bar in df.iterrows():
        day = date.strftime('%Y-%m-%d')
        o,h,l,c = map(float,(bar.Open,bar.High,bar.Low,bar.Close))
        cycle_day += 1
        added = 0.
        sold, restart = False, False
        def buy(order, price):
            nonlocal cash, shares, basis, added, extra_total
            effective = price*(1+SLIP)
            cost = effective*(1+FEE)
            needed = max(0.,cost-cash)
            if needed > 1e-8:
                cash += needed; added += needed; extra_total += needed
                deposits.append(dict(Date=day,Amount=needed,Order=order))
            basis = (basis*shares+cost)/(shares+1)
            shares += 1; cash -= cost
            trades.append(dict(Date=day,Action='BUY',Order=order,Shares=1,Price=effective,Cycle=cycle,CycleDay=cycle_day))
        def sell(order, price, count):
            nonlocal cash, shares, basis
            count = min(shares,int(count))
            if count <= 0: return False
            effective = price*(1-SLIP)
            cash += effective*(1-FEE)*count
            shares -= count
            if shares == 0: basis=0.
            trades.append(dict(Date=day,Action='SELL',Order=order,Shares=count,Price=effective,Cycle=cycle,CycleDay=cycle_day))
            return True
        bullish = bool(pd.notna(prev_close.loc[date]) and
                       prev_close.loc[date] > prev_ema60.loc[date] and
                       prev_ema20.loc[date] > prev_ema60.loc[date])
        if shares and basis > 0:
            threshold = basis*(1+tp)
            if h >= threshold:
                sell_pct = .25 if bullish else .50
                count = max(1,math.floor(shares*sell_pct))
                sold = sell('TP_25PCT_BULL' if bullish else 'TP_50PCT_OTHER',max(o,threshold),count)
                if sold:
                    tp_events += 1
                    if bullish: bull_tp_events += 1
                    restart = True
        if cycle_day > 1 and shares > 0 and l <= basis:
            buy('LIMIT_AT_BASIS',min(o,basis))
        buy('DAILY_CLOSE',c)
        if not sold and cycle_day >= cycle_days:
            count = max(1,math.floor(shares*cycle_end_pct)) if cycle_end_pct>0 else 0
            if count and sell('CYCLE_END_25PCT',c,count): cycle_sales += 1
            restart = True
        equity = cash + shares*c
        twr_factor *= equity/(prev_equity+added)
        peak = max(peak,twr_factor)
        daily.append(dict(Date=day,Cycle=cycle,CycleDay=cycle_day,Cash=cash,Shares=shares,
                          CostBasis=basis,Close=c,Equity=equity,NewDeposit=added,
                          CumulativeDeposits=extra_total,TotalPaidIn=initial+extra_total,
                          TWRPct=100*(twr_factor-1),TWRDrawdownPct=100*(twr_factor/peak-1),
                          ExposurePct=100*shares*c/equity if equity>0 else 0,
                          BullishSignalPrevClose=bullish))
        prev_equity = equity
        if restart: cycle += 1; cycle_day = 0
    return pd.DataFrame(daily),pd.DataFrame(trades),pd.DataFrame(deposits),dict(
        TakeProfitEvents=tp_events,BullTakeProfitEvents=bull_tp_events,
        CycleEndSales=cycle_sales,AdditionalDeposits=extra_total,
        FinalEquity=float(daily[-1]['Equity']),FinalShares=shares)


def yearly_stats(daily,trades,label):
    x=daily.copy()
    x['Year']=pd.to_datetime(x.Date).dt.year
    t=trades.copy()
    if len(t): t['Year']=pd.to_datetime(t.Date).dt.year
    rows=[]
    prev_factor=1.
    for year, grp in x.groupby('Year',sort=True):
        end_factor=1+float(grp.iloc[-1].TWRPct)/100
        yr_factor=end_factor/prev_factor
        # Drawdown resets at start of each calendar year (not whole-history MDD).
        curve=pd.concat([pd.Series([1.]),(1+grp.TWRPct/100).reset_index(drop=True)/prev_factor],ignore_index=True)
        drawdown=(curve/curve.cummax()-1).min()*100
        yt=t[t.Year==year] if len(t) else t
        rows.append(dict(Strategy=label,Year=int(year),TradingDays=len(grp),
            YearTWRPct=100*(yr_factor-1),YearMDDPct=drawdown,
            AdditionalDeposits=float(grp.NewDeposit.sum()),
            YearEndEquity=float(grp.iloc[-1].Equity),
            YearEndShares=int(grp.iloc[-1].Shares),
            TakeProfitEvents=int(yt.Order.str.startswith('TP_').sum()) if len(yt) else 0,
            CycleEndSales=int(yt.Order.str.startswith('CYCLE_END').sum()) if len(yt) else 0))
        prev_factor=end_factor
    return rows


def main():
    p=argparse.ArgumentParser(description='QQQM annual EMA TP backtest, NO ORDERS')
    p.add_argument('--start',default='2021-08-02')
    p.add_argument('--end',default='2026-11-05')
    p.add_argument('--capital',type=float,default=31476.98)
    p.add_argument('--out',default='qqqm_ema_tp_yearly_results')
    a=p.parse_args()
    if a.capital<=0: p.error('capital must be positive')
    # Download prior bars for EMA initialization; strategy itself starts at --start.
    warmup=(pd.Timestamp(a.start)-pd.Timedelta(days=365)).strftime('%Y-%m-%d')
    history=prices(warmup,a.end)
    if len(history.loc[history.index<pd.Timestamp(a.start)])<60:
        raise RuntimeError('Need at least 60 prior daily bars to initialize EMA')
    # EMA calculation must use warmup, not start from the first backtest date.
    history['ClosePrev']=history.Close.shift(1)
    history['EMA20Prev']=history.Close.ewm(span=20,adjust=False).mean().shift(1)
    history['EMA60Prev']=history.Close.ewm(span=60,adjust=False).mean().shift(1)
    df=history.loc[a.start:a.end,['Open','High','Low','Close','ClosePrev','EMA20Prev','EMA60Prev']].copy()
    if len(df)<2: raise RuntimeError('Not enough backtest bars')
    # EMA must not be recomputed after truncating warmup history.
    baseline,tr0,dep0,d0=simulate(df[['Open','High','Low','Close']],a.capital,.25,.25,40)
    changed,tr1,dep1,d1=simulate_ema_with_warmup(df,a.capital)
    bh0,_=matched_hold(df,a.capital,baseline)
    bh1,_=matched_hold(df,a.capital,changed)
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    rows=(yearly_stats(baseline,tr0,'BASE_TP25_SELL50')+
          yearly_stats(changed,tr1,'EMA_TP25_BULL25_OTHER50')+
          yearly_stats(bh0,pd.DataFrame(),'BUY_HOLD_MATCH_BASE')+
          yearly_stats(bh1,pd.DataFrame(),'BUY_HOLD_MATCH_EMA'))
    table=pd.DataFrame(rows)
    table.round(4).to_csv(out/'yearly_comparison.csv',index=False)
    baseline.to_csv(out/'baseline_daily.csv',index=False)
    changed.to_csv(out/'ema_strategy_daily.csv',index=False)
    tr1.to_csv(out/'ema_strategy_trades.csv',index=False)
    print('BACKTEST ONLY; no broker API, no orders')
    print('Bull regime uses PREVIOUS COMPLETED DAILY CLOSE and EMA20/EMA60.')
    print('Historical test starts with zero QQQM shares, unlike planned live initial 1 share.')
    print('Same-day OHLC fills are approximations; not guaranteed executable.')
    print(table[['Year','Strategy','YearTWRPct','YearMDDPct','AdditionalDeposits','TakeProfitEvents','CycleEndSales']].round(2).to_string(index=False))
    print('\nOverall:')
    for name, daily,diag in [('BASE',baseline,d0),('EMA',changed,d1)]:
        print(name,'TWR=',round(float(daily.iloc[-1].TWRPct),3),
              'Deposits=',round(float(daily.NewDeposit.sum()),2),
              'TP=',diag['TakeProfitEvents'],
              'Bull TP=',diag.get('BullTakeProfitEvents',0))
    print('Saved to:',out.resolve())


def simulate_ema_with_warmup(df,initial):
    # Call simulator with the precomputed EMA values while retaining its logic.
    return simulate_ema(df,initial,.25,.25,40)

if __name__=='__main__': main()
