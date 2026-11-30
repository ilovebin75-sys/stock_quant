"""STEP 8: fixed-rule, chronological out-of-sample audit (no parameter fitting).
Run from ~/stock_quant: python walkforward_audit.py
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

TICKERS = ['TSLA', 'NVDA', 'QQQ']
START_CAPITAL = 10_000.0
FEE_RATE = 0.001   # per-side proportional fee; no slippage, taxes, FX
OUTPUT = Path('walkforward_results')
PERIODS = [(2023, '2023-01-01', '2023-12-31'),
           (2024, '2024-01-01', '2024-12-31'),
           (2025, '2025-01-01', '2025-12-31'),
           (2026, '2026-01-01', '2026-12-31')]
CORE = {'TSLA': 0.40, 'NVDA': 0.70, 'QQQ': 0.60}


def prices(ticker):
    path = Path('data') / f'{ticker}.csv'
    if not path.exists():
        raise FileNotFoundError(f'{path} not found. Run stock_data.py first.')
    raw = pd.read_csv(path)
    if 'Date' in raw.columns and 'Close' in raw.columns:
        df = raw[['Date', 'Close']].copy()
        df['Date'] = pd.to_datetime(df['Date'], errors='coerce', utc=True).dt.tz_convert(None)
        df['Close'] = pd.to_numeric(df['Close'], errors='coerce')
        df = df.dropna().set_index('Date')
    else:
        # Accept the common yfinance CSV layout, including multi-row headers.
        raw = pd.read_csv(path, index_col=0, parse_dates=True)
        if 'Close' not in raw.columns:
            raise ValueError(f'{path}: cannot locate Close column. Expected Date,Close CSV.')
        df = raw[['Close']].copy()
        df['Close'] = pd.to_numeric(df['Close'], errors='coerce')
        df = df.dropna()
    df = df[~df.index.duplicated(keep='last')].sort_index()
    df = df[df['Close'] > 0]
    if len(df) < 260:
        raise ValueError(f'{ticker}: fewer than 260 valid price rows')
    return df


def signals(df, ticker):
    c = df['Close']
    ma20 = c.rolling(20).mean()
    ma50 = c.rolling(50).mean()
    ma60 = c.rolling(60).mean()
    ma200 = c.rolling(200).mean()
    # Frozen, illustrative rules; not asserted identical to earlier D/G scripts.
    d = pd.Series(CORE[ticker], index=df.index, dtype=float)
    d += (1 - CORE[ticker]) * ((c > ma200) & (ma50 > ma200)).astype(float)
    g = pd.Series(1.0, index=df.index)
    g.loc[c < ma20] = 0.8
    g.loc[c < ma200] = 0.6
    g.loc[(c < ma200) & (ma60 < ma200)] = 0.3
    b = ((c > ma200) & (ma50 > ma200)).astype(float)
    # Warmup: strategies are not evaluated until MA200 exists.
    return {'BUY_HOLD': pd.Series(1.0, index=df.index),
            'B_TREND': b, 'D_CORE': d, 'G_DEFENSE': g}, ma200.notna()


def simulate(df, target):
    """Signal at close t -> rebalance at close t+1. No future close used for signal.
    Uses integer-free fractional shares; no interest on cash. Buy-and-hold trades once.
    """
    close = df['Close']
    cash, shares = START_CAPITAL, 0.0
    previous_target = None
    records = []
    for i, (dt, px) in enumerate(close.items()):
        # Trade at current close based on *previous day's* close signal.
        desired = 0.0 if i == 0 else float(target.iloc[i-1])
        desired = float(np.clip(desired, 0, 1))
        equity_before = cash + shares * px
        fee = 0.0
        traded = 0.0
        # Only trade when signal changes. For buy & hold, buy once.
        if previous_target is None or abs(desired - previous_target) > 1e-10:
            current_stock_value = shares * px
            # Exact target weight after fee: solve cost-adjusted rebalancing.
            # For buys, x = (w*equity - current_stock_value)/(1 + w*fee_rate)
            # For sells, x = (current_stock_value - w*equity)/(1 - w*fee_rate)
            gap = desired * equity_before - current_stock_value
            if gap > 1e-9:
                traded = min(gap / (1 + desired * FEE_RATE), cash / (1 + FEE_RATE))
                fee = traded * FEE_RATE
                cash -= traded + fee
                shares += traded / px
            elif gap < -1e-9:
                traded = min(-gap / (1 - desired * FEE_RATE), current_stock_value)
                fee = traded * FEE_RATE
                cash += traded - fee
                shares -= traded / px
            previous_target = desired
        equity = cash + shares * px
        records.append((dt, equity, cash, shares, shares * px / equity if equity else 0, fee, traded))
    return pd.DataFrame(records, columns=['Date','Equity','Cash','Shares','Stock_Weight','Fee','Traded_USD']).set_index('Date')


def metrics(frame, prior_equity, ticker, name, year):
    eq = frame['Equity']
    rets = pd.concat([pd.Series([prior_equity]), eq.reset_index(drop=True)], ignore_index=True).pct_change().dropna()
    # Include initial baseline in drawdown (otherwise first-day losses disappear).
    path = pd.concat([pd.Series([prior_equity]), eq.reset_index(drop=True)], ignore_index=True)
    mdd = (path / path.cummax() - 1).min() * 100
    years = len(eq) / 252
    total = (eq.iloc[-1] / prior_equity - 1) * 100
    cagr = ((eq.iloc[-1] / prior_equity) ** (1 / years) - 1) * 100
    vol = rets.std(ddof=1)
    return dict(Ticker=ticker, Year=year, Strategy=name, Start=frame.index[0].date(),
                End=frame.index[-1].date(), Trading_Days=len(frame),
                Total_Return_Pct=round(total, 3), CAGR_Pct=round(cagr, 3),
                MDD_Pct=round(mdd, 3), Sharpe_0rf=round(rets.mean()/vol*np.sqrt(252), 3) if vol > 0 else np.nan,
                Fees_USD=round(frame['Fee'].sum(), 2),
                Traded_USD=round(frame['Traded_USD'].sum(), 2),
                Average_Weight_Pct=round(frame['Stock_Weight'].mean()*100, 2))


def main():
    OUTPUT.mkdir(exist_ok=True)
    all_rows = []
    for ticker in TICKERS:
        df = prices(ticker)
        target_map, valid = signals(df, ticker)
        df = df.loc[valid].copy()
        if df.empty:
            raise ValueError(f'{ticker}: insufficient MA200 history')
        for name, target in target_map.items():
            # Signals generated on full history before dropping warmup rows.
            target = target.loc[df.index]
            sim = simulate(df, target)
            sim.to_csv(OUTPUT / f'{ticker}_{name}_daily.csv')
            for year, start, end in PERIODS:
                segment = sim.loc[start:end]
                if len(segment) < 30:
                    continue
                idx = sim.index.get_loc(segment.index[0])
                baseline = START_CAPITAL if idx == 0 else sim['Equity'].iloc[idx-1]
                all_rows.append(metrics(segment, baseline, ticker, name, year))
        # Plot whole period, normalized to 100 at first available day
        plt.figure(figsize=(11, 5))
        for name in target_map:
            series = pd.read_csv(OUTPUT / f'{ticker}_{name}_daily.csv', index_col=0, parse_dates=True)['Equity']
            plt.plot(series.index, series / series.iloc[0] * 100, label=name)
        plt.title(f'{ticker} - Frozen Rule Comparison (normalized)')
        plt.ylabel('Index (start = 100)')
        plt.xlabel('Date')
        plt.legend()
        plt.grid(alpha=.25)
        plt.tight_layout()
        plt.savefig(OUTPUT / f'{ticker}_audit.png', dpi=140)
        plt.close()
        print(f'{ticker}: completed')
    summary = pd.DataFrame(all_rows)
    summary.to_csv(OUTPUT / 'yearly_audit.csv', index=False, encoding='utf-8-sig')
    if summary.empty:
        print('No eligible periods. Check data coverage.')
        return
    # Per-year pass criteria: both higher return and smaller absolute drawdown.
    bh = summary[summary.Strategy == 'BUY_HOLD'][['Ticker','Year','Total_Return_Pct','MDD_Pct']].rename(
        columns={'Total_Return_Pct':'BH_Return','MDD_Pct':'BH_MDD'})
    comp = summary.merge(bh, on=['Ticker','Year'], how='left')
    comp['Excess_Return_Pp'] = (comp['Total_Return_Pct'] - comp['BH_Return']).round(3)
    comp['MDD_Improvement_Pp'] = (comp['MDD_Pct'] - comp['BH_MDD']).round(3)
    comp['Pass_Both'] = (comp['Excess_Return_Pp'] > 0) & (comp['MDD_Improvement_Pp'] > 0)
    comp.to_csv(OUTPUT / 'vs_buyhold.csv', index=False, encoding='utf-8-sig')
    print('\nValidation 2026 (if present):')
    print(comp[comp.Year == 2026][['Ticker','Strategy','Total_Return_Pct','MDD_Pct','Sharpe_0rf','Excess_Return_Pp','MDD_Improvement_Pp','Pass_Both']].to_string(index=False))
    print(f'\nSaved to: {OUTPUT.resolve()}')
    print('CAUTION: fixed rules, NOT optimized walk-forward training. 2026 has already been inspected in prior work.')

if __name__ == '__main__':
    main()
