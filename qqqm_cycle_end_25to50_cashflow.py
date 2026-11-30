#!/usr/bin/env python3
"""QQQM cash-contribution cycle backtest. Research only; no broker API/orders.
Requires pandas, numpy, yfinance. Adjusted OHLC and approximate same-day fills.
"""
import argparse
import math
from pathlib import Path
import numpy as np
import pandas as pd

FEE = .0007
SLIP = .0005

def prices(start, end):
    import yfinance as yf
    end_excl = (pd.Timestamp(end) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    df = yf.download('QQQM', start=start, end=end_excl, auto_adjust=True,
                     progress=False, threads=False)
    if df.empty:
        raise RuntimeError('No QQQM prices downloaded; check network/dates.')
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[['Open', 'High', 'Low', 'Close']].dropna().astype(float)
    df.index = pd.to_datetime(df.index).tz_localize(None)
    if (df <= 0).any().any() or (df.High < df.Low).any():
        raise ValueError('Invalid price data')
    return df

def simulate(df, initial, tp, cycle_end_pct, cycle_days):
    cash, shares, basis, cycle_day, cycle = float(initial), 0, 0., 0, 1
    deposits, trades, daily = [], [], []
    realized, tp_events, cycle_sales, extra_total = 0., 0, 0, 0.

    def deposit_if_needed(date, cost, order):
        nonlocal cash, extra_total
        needed = max(0., cost - cash)
        if needed > 1e-8:
            cash += needed
            extra_total += needed
            deposits.append(dict(Date=date, Amount=needed, Order=order))
        return needed

    def buy(date, order, price):
        nonlocal cash, shares, basis
        effective = price * (1 + SLIP)
        cost = effective * (1 + FEE)
        deposit_if_needed(date, cost, order)
        basis = (basis * shares + cost) / (shares + 1)
        shares += 1
        cash -= cost
        trades.append(dict(Date=date, Cycle=cycle, CycleDay=cycle_day,
                           Action='BUY', Order=order, Shares=1, Price=effective,
                           Cash=cash, Position=shares, Basis=basis))

    def sell(date, order, price, count):
        nonlocal cash, shares, basis, realized
        count = min(shares, count)
        if count <= 0:
            return False
        effective = price * (1 - SLIP)
        proceeds = effective * (1 - FEE) * count
        realized += proceeds - basis * count
        cash += proceeds
        shares -= count
        if shares == 0:
            basis = 0.
        trades.append(dict(Date=date, Cycle=cycle, CycleDay=cycle_day,
                           Action='SELL', Order=order, Shares=count, Price=effective,
                           Cash=cash, Position=shares, Basis=basis))
        return True

    prev_equity = float(initial)
    twr_factor = 1.
    max_twr_factor = 1.
    min_drawdown = 0.
    for date, bar in df.iterrows():
        day = date.strftime('%Y-%m-%d')
        o, h, l, c = map(float, (bar.Open, bar.High, bar.Low, bar.Close))
        cycle_day += 1
        before_extra = extra_total
        sold = False
        restart = False
        # Match original script's order of operations for apples-to-apples comparison.
        if shares and basis > 0:
            threshold = basis * (1 + tp)
            if h >= threshold:
                sold = sell(day, 'TAKE_PROFIT_50PCT', max(o, threshold),
                            max(1, shares // 2))
                if sold:
                    tp_events += 1
                    restart = True
        # Limit price is based on the position cost basis before today's buys.
        if cycle_day > 1 and shares > 0 and l <= basis:
            buy(day, 'LIMIT_AT_BASIS', min(o, basis))
        buy(day, 'DAILY_CLOSE', c)
        if not sold and cycle_day >= cycle_days:
            n = max(1, math.floor(shares * cycle_end_pct)) if cycle_end_pct > 0 else 0
            if n and sell(day, f'CYCLE_END_{cycle_end_pct:.0%}', c, n):
                cycle_sales += 1
            restart = True
        equity = cash + shares * c
        added = extra_total - before_extra
        # End-of-day external cash flows assumed at the beginning of the day for
        # return attribution. This is an approximation with OHLC fills.
        daily_factor = equity / (prev_equity + added)
        twr_factor *= daily_factor
        max_twr_factor = max(max_twr_factor, twr_factor)
        min_drawdown = min(min_drawdown, twr_factor / max_twr_factor - 1)
        daily.append(dict(Date=day, Cycle=cycle, CycleDay=cycle_day,
                          Cash=cash, Shares=shares, CostBasis=basis, Close=c,
                          Equity=equity, NewDeposit=added,
                          CumulativeDeposits=extra_total,
                          TotalPaidIn=initial+extra_total,
                          NetProfit=equity-initial-extra_total,
                          TWRPct=(twr_factor-1)*100,
                          TWRDrawdownPct=(twr_factor/max_twr_factor-1)*100,
                          ExposurePct=100*shares*c/equity if equity > 0 else 0))
        prev_equity = equity
        if restart:
            cycle += 1
            cycle_day = 0
    return pd.DataFrame(daily), pd.DataFrame(trades), pd.DataFrame(deposits), dict(
        TakeProfitEvents=tp_events, CycleEndSales=cycle_sales,
        RealizedPnL=realized, FinalShares=shares, FinalCash=cash,
        FinalBasis=basis, ExtraDeposits=extra_total, DepositEvents=len(deposits),
        MissedBuys=0, TWRMDDPct=min_drawdown*100)

def matched_hold(df, initial, strategy_daily):
    """Buy-and-hold using the exact same external cash deposits on the same days.
    Buys at closing price with costs, holds cash remainder; no leverage.
    """
    cash, shares, factor, peak, mdd = float(initial), 0, 1., 1., 0.
    prev_equity = float(initial)
    rows = []
    for date, bar in df.iterrows():
        i = len(rows)
        new_deposit = float(strategy_daily.iloc[i].NewDeposit)
        cash += new_deposit
        close = float(bar.Close)
        unit = close*(1+SLIP)*(1+FEE)
        n = max(0, math.floor((cash + 1e-9)/unit))
        shares += n
        cash -= n*unit
        equity = cash+shares*close
        factor *= equity/(prev_equity+new_deposit)
        peak = max(peak, factor)
        mdd = min(mdd, factor/peak-1)
        rows.append(dict(Date=date.strftime('%Y-%m-%d'), Cash=cash,
                         Shares=shares, Close=close, Equity=equity,
                         NewDeposit=new_deposit, TWRPct=100*(factor-1),
                         TWRDrawdownPct=100*(factor/peak-1)))
        prev_equity = equity
    return pd.DataFrame(rows), 100*mdd

def xirr(initial, deposits, end_date, final_equity, start_date):
    """Annualized money-weighted IRR; deposits negative, terminal equity positive."""
    t0 = pd.Timestamp(start_date)
    cashflows = [(0., -float(initial))]
    for _, r in deposits.iterrows():
        years = (pd.Timestamp(r.Date)-t0).days/365.25
        cashflows.append((years, -float(r.Amount)))
    cashflows.append(((pd.Timestamp(end_date)-t0).days/365.25, float(final_equity)))
    def npv(rate):
        return sum(amount/(1+rate)**years for years, amount in cashflows)
    lo, hi = -0.9999, 1.
    while npv(hi) > 0 and hi < 1e7:
        hi = 2*hi+1
    if npv(lo)*npv(hi)>0:
        return float('nan')
    for _ in range(150):
        mid=(lo+hi)/2
        if npv(mid)>0: lo=mid
        else: hi=mid
    return 100*(lo+hi)/2

def annual_twr(daily, label):
    dates = pd.to_datetime(daily.Date)
    f = (1+daily.TWRPct/100).to_numpy()
    rows=[]
    for year in sorted(dates.dt.year.unique()):
        indices=np.flatnonzero(dates.dt.year.to_numpy()==year)
        end_factor=f[indices[-1]]
        start_factor=f[indices[0]-1] if indices[0] else 1.
        rows.append(dict(Strategy=label, Year=int(year), TWRReturnPct=100*(end_factor/start_factor-1)))
    return rows

def main():
    ap=argparse.ArgumentParser(description='QQQM 25%-50% cycle-end sell optimization; NO LIVE ORDERS')
    ap.add_argument('--start', default='2021-08-02')
    ap.add_argument('--end', default='2026-11-05')
    ap.add_argument('--capital', type=float, default=31476.98)
    ap.add_argument('--tp', type=float, default=.25)
    ap.add_argument('--cycle-days', type=int, default=40)
    ap.add_argument('--out', default='qqqm_cycle_end_25to50_results')
    args=ap.parse_args()
    if args.capital<=0 or not (0<args.tp<10) or args.cycle_days<1:
        ap.error('Invalid parameters')
    df=prices(args.start,args.end)
    if len(df)<2: raise ValueError('Insufficient historical data')
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    summaries=[]; annual=[]
    for pct in [25,30,35,40,45,50]:
        name=f'CYCLE_END_SELL_{pct:02d}PCT'
        daily,trades,deposits,diag=simulate(df,args.capital,args.tp,pct/100,args.cycle_days)
        hold_daily,hold_mdd=matched_hold(df,args.capital,daily)
        total_paid=args.capital+diag['ExtraDeposits']
        end=str(daily.iloc[-1].Date)
        start=str(daily.iloc[0].Date)
        # Benchmark must use the same cashflow dates and amounts.
        bh_xirr=xirr(args.capital,deposits,end,float(hold_daily.iloc[-1].Equity),start)
        strategy_xirr=xirr(args.capital,deposits,end,float(daily.iloc[-1].Equity),start)
        summaries.append(dict(Strategy=name,CycleEndSellPct=pct,TakeProfitPct=args.tp*100,
            InitialCapital=args.capital,AdditionalDeposits=diag['ExtraDeposits'],
            TotalPaidIn=total_paid,
            FinalEquity=float(daily.iloc[-1].Equity),NetProfit=float(daily.iloc[-1].Equity)-total_paid,
            SimpleROIOnPaidInPct=100*(float(daily.iloc[-1].Equity)/total_paid-1),
            TWRPct=float(daily.iloc[-1].TWRPct),
            XIRRAnnualPct=strategy_xirr,MatchedBuyHoldFinalEquity=float(hold_daily.iloc[-1].Equity),
            MatchedBuyHoldTWRPct=float(hold_daily.iloc[-1].TWRPct),
            MatchedBuyHoldMDDPct=hold_mdd,MatchedBuyHoldXIRRAnnualPct=bh_xirr,
            TWRExcessPctPoints=float(daily.iloc[-1].TWRPct)-float(hold_daily.iloc[-1].TWRPct),
            Trades=len(trades),AvgExposurePct=float(daily.ExposurePct.mean()),
            **diag))
        annual.extend(annual_twr(daily,name))
        if pct==25:
            daily.to_csv(out/'reference_25pct_daily.csv',index=False)
            trades.to_csv(out/'reference_25pct_trades.csv',index=False)
            deposits.to_csv(out/'reference_25pct_deposits.csv',index=False)
            hold_daily.to_csv(out/'reference_25pct_matched_buy_hold_daily.csv',index=False)
    result=pd.DataFrame(summaries).sort_values('TWRPct',ascending=False)
    result.round(4).to_csv(out/'ranked_by_twr.csv',index=False)
    result.sort_values('XIRRAnnualPct',ascending=False).round(4).to_csv(out/'ranked_by_xirr.csv',index=False)
    pd.DataFrame(annual).round(4).to_csv(out/'yearly_twr.csv',index=False)
    print('RESEARCH ONLY; NO BROKER API OR LIVE ORDERS')
    print('Cycle-end sale percentages: 25, 30, 35, 40, 45, 50; TP 25%, sell 50%.')
    print('Cash shortfall: deposit exact needed amount before each eligible buy.')
    print('Benchmark receives identical deposits on identical dates; close buy-and-hold.')
    print('TWR is flow-adjusted, XIRR is annualized money-weighted, simple ROI is NOT annualized.')
    print('OHLC execution sequencing approximate; adjusted prices are not actual tradable quotes.')
    print(result[['Strategy','AdditionalDeposits','FinalEquity','NetProfit','TWRPct',
                  'TWRMDDPct','XIRRAnnualPct','MatchedBuyHoldTWRPct']].round(2).to_string(index=False))
    print('Saved to',out.resolve())
if __name__=='__main__': main()
