"""STEP 7: G defensive core vs D/E/F and buy & hold.
Place next to backtest_def.py, run: python backtest_g.py
Uses historical OHLCV in data/{TSLA,NVDA,QQQ}.csv.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from backtest_def import (TICKERS, TRAIN_START, TRAIN_END, VALID_START,
                          load_prices, indicators, target_weights, simulate, metrics)

OUT = Path('backtest_g_results')
# These are hypotheses, NOT optimized per ticker or using validation results.
MIN_DAYS_BETWEEN_CHANGES = 10
ATR_MULTIPLIER = 3.0


def g_weights(df):
    """Core holding with trend/ATR drawdown overlay, no leverage.

    All conditions evaluated at each day's close. Orders fill at next close
    through the shared simulator. Trailing high is calculated from historical
    prices only, reset after major weakness and restarted on recovery.
    """
    close = df['Close']
    ma20, ma60, ma200 = df['MA20'], df['MA60'], df['MA200']
    atr = df['ATR14']
    weights = pd.Series(index=df.index, dtype=float)
    peak = np.nan
    last_change = -MIN_DAYS_BETWEEN_CHANGES
    current = 1.0

    for i, day in enumerate(df.index):
        price = float(close.iloc[i])
        long_ma = float(ma200.iloc[i])
        medium_ma = float(ma60.iloc[i])
        short_ma = float(ma20.iloc[i])
        atr_now = float(atr.iloc[i])
        if not np.isfinite(long_ma) or not np.isfinite(atr_now):
            weights.iloc[i] = 1.0
            continue

        # Running peak since the last long-term trend recovery; no future data.
        if price > long_ma and (i == 0 or float(close.iloc[i-1]) <= float(ma200.iloc[i-1])):
            peak = price
        peak = max(peak, price) if np.isfinite(peak) else price
        atr_stop = price < peak - ATR_MULTIPLIER * atr_now

        if price < long_ma and medium_ma < long_ma:
            desired = 0.30
        elif price < long_ma:
            desired = 0.60
        elif price < medium_ma or (atr_stop and price < short_ma):
            desired = 0.80
        else:
            desired = 1.00

        # Suppress frequent rebalancing, except immediate severe-trend defense.
        emergency = desired == 0.30 and current != 0.30
        if (desired != current and
                (i - last_change >= MIN_DAYS_BETWEEN_CHANGES or emergency)):
            current = desired
            last_change = i
        weights.iloc[i] = current
    return weights


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    summary = []
    for ticker in TICKERS:
        d = indicators(load_prices(ticker))
        old = target_weights(d, ticker)
        old['G_core_risk'] = g_weights(d)
        required = ['MA200', 'MA50', 'MA60', 'MA20', 'BREAK20', 'ATR14']
        eligible = d.dropna(subset=required).index
        if len(eligible) < 2:
            raise ValueError(f'{ticker}: 200일 이상 데이터가 필요합니다.')
        first_eligible = eligible[1]
        splits = [
            ('TRAIN', max(pd.Timestamp(TRAIN_START), first_eligible), pd.Timestamp(TRAIN_END)),
            ('VALIDATION', max(pd.Timestamp(VALID_START), first_eligible), d.index[-1]),
        ]
        for split, start, end in splits:
            if start > end or len(d.loc[start:end]) < 20:
                raise ValueError(f'{ticker} {split}: 분석 기간 데이터 부족')
            curves = pd.DataFrame(index=d.loc[start:end].index)
            for name, weights in old.items():
                bt = simulate(d['Close'], weights, start, end)
                summary.append(metrics(bt, ticker, name, split))
                curves[name] = bt['Equity']
                if name == 'G_core_risk':
                    bt.assign(Signal_Weight=weights.reindex(bt.index)).to_csv(
                        OUT / f'{ticker}_{split}_G_detail.csv', encoding='utf-8-sig')
            curves.to_csv(OUT / f'{ticker}_{split}_curves.csv', encoding='utf-8-sig')
            ax = curves.plot(figsize=(11, 5), title=f'{ticker} {split} | D/E/F/G vs Buy & Hold')
            ax.set_ylabel('Portfolio value (USD)')
            ax.grid(alpha=0.25)
            plt.tight_layout()
            plt.savefig(OUT / f'{ticker}_{split}.png', dpi=150)
            plt.close()
            print(f'{ticker} {split}: {curves.index[0].date()} ~ {curves.index[-1].date()}')

    table = pd.DataFrame(summary)
    table.to_csv(OUT / 'performance_summary.csv', index=False, encoding='utf-8-sig')
    print('\n=== Results (VALIDATION is not untouched out-of-sample data) ===')
    print(table[['Ticker', 'Split', 'Strategy', 'Return_pct', 'CAGR_pct', 'MDD_pct', 'Sharpe_0rf', 'Fees_USD']].to_string(index=False))
    print(f'\nSaved to {OUT.resolve()}')
    print('WARNING: No guarantee of excess returns; 2026 data has already been inspected.')


if __name__ == '__main__':
    main()
