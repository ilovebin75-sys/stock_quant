"""STEP 16: Inverse volatility, 45% weight cap, and volatility risk-off.

Run from ~/stock_quant: python step16_hybrid.py
Needs step14_portfolio.py, step15_allocation.py and data/{TSLA,NVDA,QQQ}.csv.
The 2023-2026 period is repeatedly inspected; this is NOT blind OOS.
"""
from pathlib import Path
import numpy as np
import pandas as pd
from step14_portfolio import load_prices, TICKERS, START, END, INITIAL, FEE
from step15_allocation import trade_to_target

OUT = Path('step16_results')
STRATEGIES = ('EQUAL_BUY_HOLD', 'INVERSE_VOL_60', 'VOL_CAP45', 'VOL_CAP45_CASH20')
LOOKBACK = 60
CAP = 0.45
RISK_OFF_QQQ_VOL = 0.35  # annualized 60-day realized QQQ volatility, predeclared illustrative threshold
RISK_OFF_CASH = 0.20


def capped_allocation(weights, cap=CAP):
    """Water-fill a long-only, fully invested allocation under an individual cap."""
    weights = np.asarray(weights, dtype=float)
    if len(weights) * cap < 1 - 1e-12:
        raise ValueError('Infeasible cap')
    if np.any(weights < 0) or not np.isfinite(weights).all() or weights.sum() <= 0:
        raise ValueError('Invalid allocation')
    weights = weights / weights.sum()
    result = np.zeros_like(weights)
    free = np.ones(len(weights), dtype=bool)
    remaining = 1.0
    for _ in range(len(weights) + 1):
        if not free.any():
            break
        proposal = remaining * weights[free] / weights[free].sum()
        over = proposal > cap + 1e-12
        if not over.any():
            result[free] = proposal
            remaining = 0
            break
        indices = np.flatnonzero(free)
        result[indices[over]] = cap
        free[indices[over]] = False
        remaining -= cap * int(over.sum())
    if abs(result.sum() - 1) > 1e-9 or result.max() > cap + 1e-9:
        raise ArithmeticError('Allocation failed cap or budget constraint')
    return result


def targets(prices):
    daily = prices.pct_change(fill_method=None)
    vol = daily.rolling(LOOKBACK).std() * np.sqrt(252)
    return vol


def simulate(prices, strategy, vol):
    cash, shares = float(INITIAL), np.zeros(len(TICKERS))
    months = prices.index.to_period('M')
    rows = []
    for i, (date, px_row) in enumerate(prices.iterrows()):
        px = px_row.to_numpy(dtype=float)
        first_buy = i == 1
        monthly = i > 1 and months[i] != months[i - 1]
        rebalance = first_buy or (monthly and strategy != 'EQUAL_BUY_HOLD')
        target = None
        reason = ''
        signal_vol = np.nan
        if rebalance:
            if first_buy or strategy == 'EQUAL_BUY_HOLD':
                target = np.ones(len(TICKERS)) / len(TICKERS)
                reason = 'INITIAL'
            else:
                # Yesterday's completed volatility is the latest available signal.
                sigma = vol.iloc[i-1].to_numpy(dtype=float)
                if not np.isfinite(sigma).all() or np.any(sigma <= 0):
                    raise ValueError(f'Missing or invalid lagged vol at {date}')
                inv = 1 / sigma
                target = inv / inv.sum()
                if strategy in ('VOL_CAP45', 'VOL_CAP45_CASH20'):
                    target = capped_allocation(target)
                if strategy == 'VOL_CAP45_CASH20':
                    qqq_index = list(TICKERS).index('QQQ')
                    signal_vol = sigma[qqq_index]
                    if signal_vol > RISK_OFF_QQQ_VOL:
                        target *= (1 - RISK_OFF_CASH)
                        reason = 'RISK_OFF'
                    else:
                        reason = 'NORMAL'
                else:
                    reason = 'MONTHLY'
        traded = fee = 0.0
        if target is not None:
            cash, shares, traded, fee = trade_to_target(cash, shares, px, target, fee=FEE)
        equity = cash + shares @ px
        if cash < -1e-7 or (shares < -1e-8).any() or equity <= 0:
            raise ArithmeticError('Invalid portfolio accounting')
        rec = {'Date': date, 'Strategy': strategy, 'Equity': equity, 'Cash': cash,
               'Cash_Weight': cash/equity, 'Traded_USD': traded, 'Fees_USD': fee,
               'Trade_Reason': reason, 'Lagged_QQQ_Vol_On_Trade': signal_vol}
        for j, ticker in enumerate(TICKERS):
            rec[f'{ticker}_Weight'] = shares[j] * px[j] / equity
            rec[f'{ticker}_Shares'] = shares[j]
        rec['Max_Weight'] = max(rec[f'{ticker}_Weight'] for ticker in TICKERS)
        if abs(rec['Cash_Weight'] + sum(rec[f'{ticker}_Weight'] for ticker in TICKERS) - 1) > 1e-8:
            raise ArithmeticError('Weights do not sum to 100%')
        rows.append(rec)
    return pd.DataFrame(rows).set_index('Date')


def summarize(d):
    equity = d['Equity']
    path = pd.concat([pd.Series([INITIAL]), equity.reset_index(drop=True)], ignore_index=True)
    r = path.pct_change().dropna()
    sd = r.std(ddof=1)
    return {'Final_USD': equity.iloc[-1],
            'Return_Pct': (equity.iloc[-1]/INITIAL - 1)*100,
            'CAGR_Pct': ((equity.iloc[-1]/INITIAL)**(252/len(d)) - 1)*100,
            'MDD_Pct': (path/path.cummax() - 1).min()*100,
            'Sharpe_0rf': r.mean()/sd*np.sqrt(252) if sd > 0 else np.nan,
            'Fees_USD': d['Fees_USD'].sum(),
            'Trade_Days': int((d['Traded_USD'] > 1e-8).sum()),
            'Max_Single_Weight_Pct': d['Max_Weight'].max()*100,
            'Days_Above_45_Pct': int((d['Max_Weight'] > CAP + 1e-8).sum()),
            'Avg_Cash_Pct': d['Cash_Weight'].mean()*100,
            'Days_Cash_Above_10_Pct': int((d['Cash_Weight'] > .10).sum()),
            'Risk_Off_Rebalances': int((d['Trade_Reason'] == 'RISK_OFF').sum())}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raw = load_prices()
    vol = targets(raw)
    eligible = ((raw.index >= pd.Timestamp(START)) &
                (raw.index <= pd.Timestamp(END)) & vol.notna().all(axis=1))
    p = raw.loc[eligible]
    if len(p) < 100:
        raise ValueError('Insufficient common history in requested period')
    results, yearly = [], []
    for strategy in STRATEGIES:
        d = simulate(p, strategy, vol.loc[p.index])
        d.to_csv(OUT / f'{strategy}_daily.csv', encoding='utf-8-sig')
        results.append({'Strategy': strategy, 'Start': str(p.index[0].date()),
                        'End': str(p.index[-1].date()), 'Days': len(p), **summarize(d)})
        prior = INITIAL
        for year, subset in d.groupby(d.index.year):
            end_value = subset['Equity'].iloc[-1]
            yearly.append({'Strategy': strategy, 'Year': int(year),
                           'Return_Pct': (end_value/prior - 1)*100})
            prior = end_value
    s = pd.DataFrame(results)
    bh = s.loc[s.Strategy == 'EQUAL_BUY_HOLD'].iloc[0]
    s['Excess_Return_Pp'] = s['Return_Pct'] - bh['Return_Pct']
    s['MDD_Improvement_Pp'] = s['MDD_Pct'] - bh['MDD_Pct']
    s['Pass_Both'] = (s['Excess_Return_Pp'] > 0) & (s['MDD_Improvement_Pp'] > 0)
    s.round(4).to_csv(OUT / 'hybrid_summary.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(yearly).round(4).to_csv(OUT / 'annual_returns.csv', index=False, encoding='utf-8-sig')
    print('\n=== STEP 16: Hybrid allocation comparison ===')
    print(s[['Strategy','Return_Pct','CAGR_Pct','MDD_Pct','Sharpe_0rf',
             'Max_Single_Weight_Pct','Avg_Cash_Pct','Fees_USD','Pass_Both']]
          .round(3).to_string(index=False))
    print('\nResults:', OUT.resolve())
    print('45% is a monthly TARGET cap, NOT a guaranteed daily holding cap.')
    print('No dividends, cash interest, taxes, FX, slippage or borrowing.')
    print('Historical research period was repeatedly examined; NOT blind OOS.')


if __name__ == '__main__':
    main()
