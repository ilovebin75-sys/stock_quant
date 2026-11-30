"""TSLA/NVDA/QQQ: D/E/F vs buy-and-hold, train/validation separated.
Run from ~/stock_quant: python backtest_def.py
Requires: pandas, numpy, matplotlib. Reads data/{TICKER}.csv.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

TICKERS = ('TSLA', 'NVDA', 'QQQ')
TRAIN_START = '2022-01-01'
TRAIN_END = '2025-12-31'
VALID_START = '2026-01-01'
INITIAL_CASH = 10_000.0
COST_RATE = 0.001  # per-side proportional trading fee/slippage assumption
D_CORE = {'TSLA': 0.40, 'NVDA': 0.70, 'QQQ': 0.60}
OUT = Path('backtest_def_results')


def load_prices(ticker):
    path = Path('data') / f'{ticker}.csv'
    if not path.exists():
        raise FileNotFoundError(f'{path} 없음: python stock_data.py 실행 후 재시도')
    df = pd.read_csv(path, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(x).strip().title() for x in df.columns]
    if not {'Close', 'High', 'Low'}.issubset(df.columns):
        raise ValueError(f'{path}: Close, High, Low 열이 필요합니다. 현재 열={list(df.columns)}')
    df.index = pd.to_datetime(df.index, utc=True).tz_localize(None).normalize()
    df = df.loc[~df.index.duplicated(keep='last')].sort_index()
    for c in ('Close', 'High', 'Low'):
        df[c] = pd.to_numeric(df[c], errors='coerce')
    df = df.dropna(subset=['Close', 'High', 'Low'])
    df = df.loc[(df['Close'] > 0) & (df['High'] > 0) & (df['Low'] > 0)].copy()
    return df


def indicators(df):
    d = df.copy()
    c = d['Close']
    for n in (20, 50, 60, 200):
        d[f'MA{n}'] = c.rolling(n, min_periods=n).mean()
    d['BREAK20'] = d['High'].shift(1).rolling(20, min_periods=20).max()
    prev = c.shift(1)
    tr = pd.concat([(d['High']-d['Low']).abs(),
                    (d['High']-prev).abs(), (d['Low']-prev).abs()], axis=1).max(axis=1)
    d['ATR14'] = tr.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    d['VOL20'] = c.pct_change().rolling(20).std() * np.sqrt(252)
    return d


def target_weights(d, ticker):
    c = d['Close']
    up = c > d['MA200']
    strong = up & (d['MA50'] > d['MA200'])
    weak = (c < d['MA200']) & (d['MA50'] < d['MA200'])

    # D: core holding + tactical sleeve (half/full according to trend)
    core = D_CORE[ticker]
    d_weight = pd.Series(core, index=d.index, dtype=float)
    d_weight.loc[up] = core + (1-core)*0.5
    d_weight.loc[strong] = 1.0

    # E: breakout + volatility-based sizing; unlevered and bounded 0..1
    # Hold a modest 30% base while above MA200, add on 20-day breakout.
    breakout = c > d['BREAK20']
    raw = pd.Series(0.0, index=d.index)
    raw.loc[up] = 0.30
    raw.loc[up & (d['MA20'] > d['MA60'])] = 0.60
    raw.loc[up & breakout & (d['MA20'] > d['MA60'])] = 1.0
    # Smooth exposure to volatility; high ATR reduces exposure.
    atr_ratio = (d['ATR14'] / c).replace(0, np.nan)
    vol_factor = (0.035 / atr_ratio).clip(lower=0.4, upper=1.0).fillna(0.4)
    e_weight = (raw * vol_factor).clip(0, 1)

    # F: long-term holding; reduce to 50% only when both price and MA50 < MA200.
    f_weight = pd.Series(1.0, index=d.index)
    f_weight.loc[weak] = 0.50
    return {'D_core_trend': d_weight, 'E_breakout_ATR': e_weight,
            'F_hold_defense': f_weight,
            'BUY_HOLD': pd.Series(1.0, index=d.index)}


def simulate(close, target, start, end):
    """End-of-day fills at day t close using only signal at day t-1 close.
    Initial purchase on first evaluation close; no returns assumed before first fill.
    Shares/cash marked-to-market daily; trades use fee on traded notional.
    """
    dates = close.loc[start:end].index
    if len(dates) < 2:
        raise ValueError(f'{start}~{end} 기간에 거래일이 부족합니다.')
    cash, shares = INITIAL_CASH, 0.0
    prev_date = close.index[close.index.get_loc(dates[0]) - 1] if close.index.get_loc(dates[0]) > 0 else None
    if prev_date is None:
        raise ValueError('평가 시작 이전에 신호를 계산할 데이터가 없습니다.')
    rows = []
    for day in dates:
        price = float(close.loc[day])
        equity_pre = cash + shares * price
        # Signal from PREVIOUS session close. Never use today's closing signal.
        w = float(np.clip(target.loc[prev_date], 0, 1))
        desired_shares = equity_pre * w / price
        delta = desired_shares - shares
        # Cap buy order to available cash inclusive of cost.
        if delta > 0:
            delta = min(delta, cash / (price * (1 + COST_RATE)))
        # Exact sale shares; no shorting.
        if delta < 0:
            delta = max(delta, -shares)
        notional = abs(delta) * price
        fee = notional * COST_RATE
        cash -= delta * price + fee
        shares += delta
        equity = cash + shares * price
        rows.append((day, equity, shares*price/equity if equity else 0,
                     notional, fee, cash, shares))
        prev_date = day
    result = pd.DataFrame(rows, columns=['Date', 'Equity', 'Weight', 'Trade_Notional',
                                          'Fee', 'Cash', 'Shares']).set_index('Date')
    return result


def metrics(result, ticker, strategy, split):
    equity = result['Equity']
    returns = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    final = equity.iloc[-1]
    total = 100*(final / INITIAL_CASH - 1)
    cagr = 100*((final / INITIAL_CASH)**(1/years)-1) if years > 0 else np.nan
    mdd = 100*(equity / equity.cummax()-1).min()
    vol = 100*returns.std()*np.sqrt(252)
    sharpe = returns.mean()/returns.std()*np.sqrt(252) if returns.std() > 0 else np.nan
    return dict(Ticker=ticker, Split=split, Strategy=strategy,
                Start=str(equity.index[0].date()), End=str(equity.index[-1].date()),
                Final_USD=round(final, 2), Return_pct=round(total, 2),
                CAGR_pct=round(cagr, 2), MDD_pct=round(mdd, 2),
                Volatility_pct=round(vol, 2), Sharpe_0rf=round(sharpe, 3),
                Avg_weight_pct=round(100*result['Weight'].mean(), 2),
                Fees_USD=round(result['Fee'].sum(), 2),
                Traded_USD=round(result['Trade_Notional'].sum(), 2))


def main():
    OUT.mkdir(exist_ok=True)
    all_rows = []
    for ticker in TICKERS:
        d = indicators(load_prices(ticker))
        weights = target_weights(d, ticker)
        # A common warmup; all strategies use the same eligible date range.
        eligible = d.dropna(subset=['MA200', 'MA50', 'MA60', 'MA20', 'BREAK20', 'ATR14']).index
        if len(eligible) < 2:
            raise ValueError(f'{ticker}: 200일 지표를 만들 데이터가 부족합니다.')
        first_eligible = eligible[1]  # prior-session signal is fully formed
        train_start = max(pd.Timestamp(TRAIN_START), first_eligible)
        splits = [('TRAIN', train_start, pd.Timestamp(TRAIN_END)),
                  ('VALIDATION', max(pd.Timestamp(VALID_START), first_eligible), d.index[-1])]
        for split, start, end in splits:
            if start > end or len(d.loc[start:end]) < 20:
                raise ValueError(f'{ticker} {split}: 분석 기간에 20거래일 이상 필요합니다.')
            curves = pd.DataFrame(index=d.loc[start:end].index)
            for name, w in weights.items():
                bt = simulate(d['Close'], w, start, end)
                all_rows.append(metrics(bt, ticker, name, split))
                curves[name] = bt['Equity']
                bt.to_csv(OUT / f'{ticker}_{split}_{name}_trades.csv')
            curves.to_csv(OUT / f'{ticker}_{split}_curves.csv')
            ax = curves.plot(figsize=(11, 5), title=f'{ticker} {split} | D/E/F vs Buy & Hold')
            ax.set_ylabel('Portfolio value (USD)')
            ax.grid(alpha=0.25)
            plt.tight_layout()
            plt.savefig(OUT / f'{ticker}_{split}.png', dpi=140)
            plt.close()
            print(f'{ticker} {split}: {curves.index[0].date()} ~ {curves.index[-1].date()} 완료')
    summary = pd.DataFrame(all_rows)
    summary.to_csv(OUT / 'performance_summary.csv', index=False, encoding='utf-8-sig')
    print('\n=== 기간별 성과 비교 (VALIDATION 결과를 별도로 확인) ===')
    print(summary[['Ticker', 'Split', 'Strategy', 'Return_pct', 'CAGR_pct', 'MDD_pct', 'Sharpe_0rf']].to_string(index=False))
    print(f'\n저장 위치: {OUT.resolve()}')
    print('주의: 과거 성과는 미래 수익을 보장하지 않으며, 매개변수 최적화는 수행하지 않았습니다.')


if __name__ == '__main__':
    main()
