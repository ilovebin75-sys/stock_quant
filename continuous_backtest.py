"""STEP 9 — continuous, cost-consistent strategy audit.
Run: python continuous_backtest.py (from ~/stock_quant)
Requires: pandas numpy matplotlib and data/{TSLA,NVDA,QQQ}.csv
Frozen illustrative strategies; no fitting, no look-ahead signal use.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

TICKERS = ('TSLA', 'NVDA', 'QQQ')
INITIAL = 10000.0
FEE = 0.001
START = '2023-01-01'
END = '2026-12-31'
OUTPUT = Path('continuous_results')
CORE = {'TSLA': .40, 'NVDA': .70, 'QQQ': .60}


def load(ticker):
    path = Path('data') / f'{ticker}.csv'
    if not path.exists():
        raise FileNotFoundError(f'{path} not found. Run stock_data.py first.')
    raw = pd.read_csv(path)
    if 'Date' not in raw.columns or 'Close' not in raw.columns:
        raise ValueError(f'{path}: expected Date and Close columns')
    date = pd.to_datetime(raw['Date'], errors='coerce', utc=True).dt.tz_convert(None)
    close = pd.to_numeric(raw['Close'], errors='coerce')
    df = pd.DataFrame({'Date': date, 'Close': close}).dropna().set_index('Date')
    df = df.loc[~df.index.duplicated(keep='last')].sort_index()
    df = df.loc[df['Close'] > 0]
    if len(df) < 260:
        raise ValueError(f'{ticker}: insufficient history for 200-day MA')
    return df


def targets(df, ticker):
    c = df['Close']
    m20 = c.rolling(20).mean()
    m50 = c.rolling(50).mean()
    m60 = c.rolling(60).mean()
    m200 = c.rolling(200).mean()
    trend = (c > m200) & (m50 > m200)
    core = CORE[ticker]
    d = core + (1 - core) * trend.astype(float)
    g = pd.Series(1., index=df.index)
    g.loc[c < m20] = .8
    g.loc[c < m200] = .6
    g.loc[(c < m200) & (m60 < m200)] = .3
    strategies = {
        'BUY_HOLD': pd.Series(1., index=df.index),
        'B_TREND': trend.astype(float),
        'D_CORE': d,
        'G_DEFENSE': g,
    }
    return strategies, m200.notna()


def simulate(df, desired):
    """Execute yesterday's close signal at today's close; rebalance only on target changes.

    Fractional shares, cash earns 0%, fee on buy and sell including initial buy.
    Returns include mark-to-market at each day's close and paid trading fees.
    """
    cash, shares = INITIAL, 0.
    last_target = None
    rows = []
    for i, (date, price) in enumerate(df['Close'].items()):
        w = 0. if i == 0 else float(desired.iloc[i - 1])
        if not np.isfinite(w) or not (0 <= w <= 1):
            raise ValueError(f'Invalid weight on {date}: {w}')
        equity_pre = cash + shares * price
        fee, turnover = 0., 0.
        if last_target is None or abs(w - last_target) > 1e-12:
            stock_value = shares * price
            gap = w * equity_pre - stock_value
            if gap > 1e-10:
                turnover = min(gap / (1 + w * FEE), cash / (1 + FEE))
                fee = turnover * FEE
                cash -= turnover + fee
                shares += turnover / price
            elif gap < -1e-10:
                turnover = min(-gap / (1 - w * FEE), stock_value)
                fee = turnover * FEE
                cash += turnover - fee
                shares -= turnover / price
            last_target = w
        equity = cash + shares * price
        if cash < -1e-6 or shares < -1e-8:
            raise ArithmeticError('Negative cash/shares; check rebalance math')
        rows.append((date, price, equity, cash, shares, shares * price / equity,
                     w, fee, turnover))
    return pd.DataFrame(rows, columns=['Date','Close','Equity','Cash','Shares',
        'Stock_Weight','Target_Weight','Fee_USD','Traded_USD']).set_index('Date')


def stats(frame, baseline, ticker, name, period):
    eq = frame['Equity']
    # Period baseline is previous close's equity, not a reset of the account.
    path = pd.concat([pd.Series([baseline]), eq.reset_index(drop=True)], ignore_index=True)
    returns = path.pct_change().dropna()
    years = len(frame) / 252.
    ending = float(eq.iloc[-1])
    std = float(returns.std(ddof=1))
    return dict(Ticker=ticker, Period=period, Strategy=name,
        Start=str(frame.index[0].date()), End=str(frame.index[-1].date()),
        Trading_Days=len(frame), Starting_Equity_USD=round(baseline, 2),
        Ending_Equity_USD=round(ending, 2),
        Total_Return_Pct=round((ending / baseline - 1) * 100, 3),
        CAGR_Pct=round(((ending / baseline) ** (1 / years) - 1) * 100, 3),
        MDD_Pct=round((path / path.cummax() - 1).min() * 100, 3),
        Sharpe_0rf=round(float(returns.mean() / std * np.sqrt(252)), 3) if std > 0 else np.nan,
        Fees_USD=round(frame['Fee_USD'].sum(), 2),
        Traded_USD=round(frame['Traded_USD'].sum(), 2),
        Average_Weight_Pct=round(frame['Stock_Weight'].mean() * 100, 2))


def main():
    OUTPUT.mkdir(exist_ok=True)
    results = []
    for ticker in TICKERS:
        raw = load(ticker)
        all_targets, warm = targets(raw, ticker)
        dates = raw.index[warm & (raw.index >= pd.Timestamp(START)) &
                          (raw.index <= pd.Timestamp(END))]
        if len(dates) < 30:
            raise ValueError(f'{ticker}: no valid evaluation dates')
        df = raw.loc[dates]
        plot = pd.DataFrame(index=dates)
        for name, target in all_targets.items():
            sim = simulate(df, target.loc[dates])
            sim.to_csv(OUTPUT / f'{ticker}_{name}_daily.csv', encoding='utf-8-sig')
            plot[name] = sim['Equity']
            results.append(stats(sim, INITIAL, ticker, name, 'FULL'))
            for year in sorted(sim.index.year.unique()):
                part = sim.loc[sim.index.year == year]
                if len(part) < 30:
                    continue
                first_idx = sim.index.get_loc(part.index[0])
                before = INITIAL if first_idx == 0 else float(sim['Equity'].iloc[first_idx - 1])
                results.append(stats(part, before, ticker, name, str(year)))
        ax = (plot / INITIAL * 100).plot(figsize=(11, 5), linewidth=1.5)
        ax.set_title(f'{ticker} - Continuous Backtest (start = 100)')
        ax.set_ylabel('Portfolio index')
        ax.set_xlabel('Date')
        ax.grid(alpha=.25)
        plt.tight_layout()
        plt.savefig(OUTPUT / f'{ticker}_continuous.png', dpi=150)
        plt.close()
        print(f'{ticker}: {dates[0].date()} ~ {dates[-1].date()} completed')

    summary = pd.DataFrame(results)
    summary.to_csv(OUTPUT / 'continuous_summary.csv', index=False, encoding='utf-8-sig')
    bh = summary.loc[summary.Strategy == 'BUY_HOLD',
        ['Ticker','Period','Total_Return_Pct','MDD_Pct','Sharpe_0rf']].rename(columns={
        'Total_Return_Pct':'BH_Return_Pct','MDD_Pct':'BH_MDD_Pct',
        'Sharpe_0rf':'BH_Sharpe'})
    compare = summary.merge(bh, on=['Ticker','Period'], how='left', validate='many_to_one')
    compare['Excess_Return_Pp'] = (compare.Total_Return_Pct - compare.BH_Return_Pct).round(3)
    compare['MDD_Improvement_Pp'] = (compare.MDD_Pct - compare.BH_MDD_Pct).round(3)
    compare['Pass_Both'] = ((compare.Excess_Return_Pp > 0) &
                            (compare.MDD_Improvement_Pp > 0))
    compare.to_csv(OUTPUT / 'continuous_vs_buyhold.csv', index=False, encoding='utf-8-sig')
    print('\n=== Full-period results ===')
    print(compare.loc[compare.Period == 'FULL', ['Ticker','Strategy',
        'Total_Return_Pct','CAGR_Pct','MDD_Pct','Sharpe_0rf',
        'Excess_Return_Pp','MDD_Improvement_Pp','Fees_USD','Pass_Both']].to_string(index=False))
    print(f'\nSaved in {OUTPUT.resolve()}')
    print('Fixed rules; this is not parameter-fitted walk-forward validation.')
    print('All prices should be consistently adjusted; no slippage/tax/FX modeled.')

if __name__ == '__main__':
    main()
