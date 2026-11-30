#!/usr/bin/env python3
"""QQQM 40-trading-day cycle backtest. RESEARCH ONLY; NO LIVE ORDERS.
No leverage, borrowing, shorts, fractional shares or external contributions.
Approximate daily OHLC execution; intraday order sequencing is NOT observable.
Adjusted OHLC; dividends/cash/taxes and real broker execution not fully modeled.
"""
import argparse
from pathlib import Path
import math
import pandas as pd

DEFAULT_START = '2021-08-02'
DEFAULT_END = '2026-11-05'
DEFAULT_CAPITAL = 31476.98
FEE = 0.0007
SLIP = 0.0005
COST = FEE + SLIP


def prices(end):
    import yfinance as yf
    end_exclusive = (pd.Timestamp(end) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    df = yf.download('QQQM', start='2020-10-01', end=end_exclusive,
                     auto_adjust=True, progress=False, threads=False)
    if df.empty:
        raise RuntimeError('QQQM price download returned no data')
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[['Open', 'High', 'Low', 'Close']].dropna().astype(float).sort_index()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    if (df <= 0).any().any() or (df.High < df.Low).any():
        raise ValueError('Invalid OHLC data')
    return df


def metrics(equity, initial):
    equity = pd.Series(equity, dtype=float)
    return (100*(equity.iloc[-1]/initial-1),
            100*(equity/equity.cummax()-1).min())


def run(df, initial, tp, cycle_len, limit_offset, cycle_sell_pct=0.25):
    cash = initial
    qty = 0
    basis = 0.0  # per-share total cost basis, including entry trading costs
    cycle_day = 0
    cycle_no = 1
    trade_rows, daily_rows = [], []
    missed = 0
    tp_count = 0
    cycle_sells = 0
    realized = 0.0

    def buy(date, kind, px, count=1):
        nonlocal cash, qty, basis, missed
        effective = px*(1+SLIP)
        total = effective*(1+FEE)*count
        if cash + 1e-8 < total:
            missed += 1
            trade_rows.append(dict(Date=date, Cycle=cycle_no, Day=cycle_day,
                Action='SKIP_NO_CASH', Order=kind, Shares=0, Price=px,
                Cash=cash, Position=qty, Basis=basis, RealizedPnL=0.0))
            return False
        basis = (basis*qty+total)/(qty+count)
        qty += count
        cash -= total
        trade_rows.append(dict(Date=date, Cycle=cycle_no, Day=cycle_day,
            Action='BUY', Order=kind, Shares=count, Price=effective,
            Cash=cash, Position=qty, Basis=basis, RealizedPnL=0.0))
        return True

    def sell(date, kind, px, count):
        nonlocal cash, qty, basis, realized
        count = min(qty, count)
        if count <= 0:
            return False
        effective = px*(1-SLIP)
        proceeds = effective*(1-FEE)*count
        pnl = proceeds - basis*count
        cash += proceeds
        realized += pnl
        qty -= count
        if qty == 0:
            basis = 0.0
        trade_rows.append(dict(Date=date, Cycle=cycle_no, Day=cycle_day,
            Action='SELL', Order=kind, Shares=count, Price=effective,
            Cash=cash, Position=qty, Basis=basis, RealizedPnL=pnl))
        return True

    for date, bar in df.iterrows():
        day = date.strftime('%Y-%m-%d')
        o, h, l, c = map(float, (bar.Open, bar.High, bar.Low, bar.Close))
        cycle_day += 1
        # Daily sell priority: use cost basis known before today's buys.
        # If opening gap exceeds TP, fill at open, otherwise at threshold if high touches.
        # This is an OHLC approximation, NOT verified intraday sequence.
        sold = False
        restart = False
        if qty and basis > 0:
            trigger = basis*(1+tp)
            if h >= trigger:
                execution = max(o, trigger)
                n = max(1, qty//2)
                sold = sell(day, 'TAKE_PROFIT_50PCT', execution, n)
                if sold:
                    tp_count += 1
                    restart = True
        # One limit buy at prior/current cost basis, decided BEFORE daily buys.
        # Assumption: limit order active at open, filled at open if gapped below,
        # otherwise at limit if daily low reaches limit. Cannot determine true
        # chronology of take-profit and limit fills using OHLC alone.
        if cycle_day > 1 and qty > 0:
            limit = basis*(1-limit_offset)
            if l <= limit:
                buy(day, 'LIMIT_BELOW_AVG', min(o, limit))
        # One close buy every day (cash permitting). Initial entry also close.
        buy(day, 'DAILY_CLOSE', c)
        # A cycle ends after 40 trading days, unless TP already happened today.
        # Only one sell order per day. If TP occurs on day 40, no 25% sale.
        if not sold and cycle_day >= cycle_len:
            if qty > 0:
                n = max(1, math.floor(qty*cycle_sell_pct)) if cycle_sell_pct > 0 else 0
                if n and sell(day, f'CYCLE_END_{cycle_sell_pct:.0%}', c, n):
                    cycle_sells += 1
            restart = True
        daily_rows.append(dict(Date=day, Cycle=cycle_no, CycleDay=cycle_day,
            Cash=cash, Shares=qty, CostBasis=basis, Close=c,
            Equity=cash+qty*c, ExposurePct=(100*qty*c/(cash+qty*c)
                                              if cash+qty*c>0 else 0)))
        if restart:
            cycle_no += 1
            cycle_day = 0

    daily = pd.DataFrame(daily_rows)
    trades = pd.DataFrame(trade_rows)
    return daily, trades, dict(MissedBuys=missed, TakeProfitEvents=tp_count,
        CycleEndSales=cycle_sells, RealizedPnL=realized,
        FinalShares=qty, FinalCash=cash, FinalBasis=basis)


def hold(df, initial):
    first = float(df.iloc[0].Close)
    unit_cost = first*(1+COST)
    n = math.floor(initial/unit_cost)
    cash = initial - n*unit_cost
    return pd.Series(cash+n*df.Close.to_numpy(), index=df.index), n


def yearly(daily, name):
    s = daily.set_index(pd.to_datetime(daily.Date)).Equity
    last = None
    rows = []
    for yr, group in s.groupby(s.index.year):
        start = last if last is not None else float(s.iloc[0])
        rows.append(dict(Strategy=name, Year=int(yr), ReturnPct=100*(group.iloc[-1]/start-1)))
        last = group.iloc[-1]
    return rows



def main():
    p = argparse.ArgumentParser(description='QQQM 40-day cycle end sale optimization; BACKTEST ONLY')
    p.add_argument('--start', default=DEFAULT_START)
    p.add_argument('--end', default=DEFAULT_END)
    p.add_argument('--capital', type=float, default=DEFAULT_CAPITAL)
    p.add_argument('--tp', type=float, default=0.25)
    p.add_argument('--cycle-days', type=int, default=40)
    p.add_argument('--limit-offset', type=float, default=0.0)
    p.add_argument('--out', default='qqqm_cycle_end_optimization_results')
    a = p.parse_args()
    if a.capital <= 0 or not (0 < a.tp < 10) or a.cycle_days < 1 or not (0 <= a.limit_offset < 1):
        p.error('Invalid parameter')
    df = prices(a.end).loc[a.start:a.end]
    if len(df) < 2:
        raise ValueError('Insufficient price data')
    benchmark, _ = hold(df, a.capital)
    bh_ret, bh_dd = metrics(benchmark, a.capital)
    rows, diag_rows, annual_rows = [], [], []
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for pct in (0, 5, 10, 15, 20, 25):
        daily, trades, extra = run(df, a.capital, a.tp, a.cycle_days,
                                   a.limit_offset, pct/100)
        ret, dd = metrics(daily.Equity, a.capital)
        label = f'CYCLE_END_SELL_{pct:02d}PCT'
        rows.append(dict(Strategy=label, CycleEndSellPct=pct,
                         TakeProfitPct=a.tp*100, ReturnPct=ret, MDDPct=dd,
                         FinalEquity=float(daily.Equity.iloc[-1]),
                         Trades=int((trades.Action != 'SKIP_NO_CASH').sum()),
                         AvgExposurePct=float(daily.ExposurePct.mean()),
                         ExcessPctPoints=ret-bh_ret,
                         MDDImprovementPctPoints=dd-bh_dd,
                         BothBetter=bool(ret>bh_ret and dd>bh_dd)))
        diag_rows.append(dict(Strategy=label, CycleEndSellPct=pct, **extra))
        annual_rows.extend(yearly(daily, label))
        if pct == 25:
            daily.round(4).to_csv(out/'baseline_daily.csv', index=False)
            trades.round(4).to_csv(out/'baseline_trades.csv', index=False)
    result = pd.DataFrame(rows).sort_values('ReturnPct', ascending=False)
    result.round(4).to_csv(out/'ranked_by_return.csv', index=False)
    pd.DataFrame(diag_rows).round(4).to_csv(out/'diagnostics.csv', index=False)
    pd.DataFrame(annual_rows).round(4).to_csv(out/'yearly.csv', index=False)
    print('RESEARCH ONLY: NO LIVE ORDERS. Historical simulation, not verified execution.')
    print('Data: adjusted OHLC; same-day order sequencing is approximate.')
    print('TP: %.1f%%, sell 50%%; cycle length: %d trading days.' % (a.tp*100, a.cycle_days))
    print('Cycle-end sale fractions: 0, 5, 10, 15, 20, 25%%.')
    print('Baseline 25%% uses floor(qty*0.25) and min 1 share if nonzero.')
    print('Same initial cash and fees/slippage as original.')
    print('\n', result.round(2).to_string(index=False))
    print('\nDiagnostics\n', pd.DataFrame(diag_rows).round(2).to_string(index=False))
    print('\nResults:', out.resolve())

if __name__ == '__main__':
    main()
