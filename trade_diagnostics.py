"""STEP 10: audit lost upside, downside protection, timing and trading costs.
Run alongside continuous_backtest.py after running STEP 9.
Requires pandas, numpy, matplotlib and continuous_results/*_daily.csv.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

TICKERS = ('TSLA', 'NVDA', 'QQQ')
STRATEGIES = ('B_TREND', 'D_CORE', 'G_DEFENSE')
SOURCE = Path('continuous_results')
OUTPUT = Path('diagnostics_results')
INITIAL = 10000.0
FEE_RATE = 0.001
HORIZONS = (5, 20, 60)


def read_daily(ticker, strategy):
    path = SOURCE / f'{ticker}_{strategy}_daily.csv'
    if not path.exists():
        raise FileNotFoundError(f'{path} 파일이 없습니다. python continuous_backtest.py 먼저 실행하세요.')
    df = pd.read_csv(path, encoding='utf-8-sig', parse_dates=['Date']).set_index('Date').sort_index()
    required = ['Close', 'Equity', 'Cash', 'Shares', 'Stock_Weight', 'Target_Weight', 'Fee_USD', 'Traded_USD']
    if not set(required).issubset(df.columns):
        raise ValueError(f'{path}: 누락된 컬럼 {set(required)-set(df.columns)}')
    if df.index.has_duplicates or df[required].isna().any().any():
        raise ValueError(f'{path}: 중복 날짜 또는 결측값이 있습니다.')
    return df


def simulate_without_fees(prices, targets):
    """Same STEP 9 signal/close execution, but no commissions (counterfactual)."""
    cash, shares, prev_target = INITIAL, 0., None
    equities = []
    for i, price in enumerate(prices):
        w = 0. if i == 0 else float(targets[i-1])
        equity = cash + shares * price
        if prev_target is None or abs(w-prev_target) > 1e-12:
            gap = w * equity - shares * price
            if gap > 0:
                buy = min(gap, cash)
                cash -= buy
                shares += buy / price
            elif gap < 0:
                sell = min(-gap, shares * price)
                cash += sell
                shares -= sell / price
            prev_target = w
        equities.append(cash + shares * price)
    return pd.Series(equities, index=prices.index)


def main():
    OUTPUT.mkdir(exist_ok=True)
    summaries, events, daily_exports = [], [], []
    for ticker in TICKERS:
        bh = read_daily(ticker, 'BUY_HOLD')
        for name in STRATEGIES:
            df = read_daily(ticker, name)
            if not df.index.equals(bh.index) or not np.allclose(df.Close, bh.Close):
                raise ValueError(f'{ticker}/{name}: 단순보유와 날짜 또는 종가가 다릅니다.')
            price_ret = df.Close.pct_change()
            # Prior-close holdings capture the following close-to-close price move.
            prior_weight = df.Shares.shift(1) * df.Close.shift(1) / df.Equity.shift(1)
            underweight = (1 - prior_weight).clip(lower=0, upper=1)
            # These are arithmetic daily return contributions (percentage points),
            # not an exact decomposition of compounded wealth differences.
            missed_upside = (underweight * price_ret.clip(lower=0)).sum() * 100
            avoided_downside = (-underweight * price_ret.clip(upper=0)).sum() * 100
            target_changes = df.Target_Weight.diff().fillna(df.Target_Weight.iloc[0])
            trades = df.Traded_USD > 1e-8
            reductions = trades & (target_changes < -1e-8)
            increases = trades & (target_changes > 1e-8)
            # First trading day target is zero in STEP 9; actual position changes
            # are used instead of signal-day target for identifying fills.
            executed_weight_change = df.Stock_Weight - df.Stock_Weight.shift(1).fillna(0)
            reductions = trades & (executed_weight_change < -0.001)
            increases = trades & (executed_weight_change > 0.001)
            for idx, date in enumerate(df.index):
                if not trades.iloc[idx]:
                    continue
                event = {'Ticker': ticker, 'Strategy': name, 'Date': str(date.date()),
                         'Action': 'REDUCE' if reductions.iloc[idx] else ('INCREASE' if increases.iloc[idx] else 'REBALANCE'),
                         'Trade_USD': round(float(df.Traded_USD.iloc[idx]), 2),
                         'Fee_USD': round(float(df.Fee_USD.iloc[idx]), 2),
                         'Post_Trade_Weight_Pct': round(float(df.Stock_Weight.iloc[idx])*100, 2)}
                for horizon in HORIZONS:
                    event[f'Forward_{horizon}d_Pct'] = (round((df.Close.iloc[idx+horizon]/df.Close.iloc[idx]-1)*100, 3)
                        if idx+horizon < len(df) else np.nan)
                events.append(event)
            zero_fee = simulate_without_fees(df.Close, df.Target_Weight.to_numpy())
            # Same signal and trading convention, isolating fee drag under reinvestment.
            fee_drag = (zero_fee.iloc[-1] - df.Equity.iloc[-1]) / INITIAL * 100
            bh_return = (bh.Equity.iloc[-1]/INITIAL-1)*100
            strategy_return = (df.Equity.iloc[-1]/INITIAL-1)*100
            row = {'Ticker':ticker, 'Strategy':name,
                   'Start':str(df.index[0].date()), 'End':str(df.index[-1].date()),
                   'Strategy_Return_Pct':round(strategy_return,3),
                   'BuyHold_Return_Pct':round(bh_return,3),
                   'Excess_Return_Pp':round(strategy_return-bh_return,3),
                   'Average_Stock_Weight_Pct':round(df.Stock_Weight.mean()*100,2),
                   'Missed_Upside_Arithmetic_Pp':round(missed_upside,3),
                   'Avoided_Downside_Arithmetic_Pp':round(avoided_downside,3),
                   'Total_Fees_USD':round(df.Fee_USD.sum(),2),
                   'Fee_Drag_vs_ZeroFee_Pp':round(fee_drag,3),
                   'Trade_Count':int(trades.sum()),
                   'Reduction_Count':int(reductions.sum()),
                   'Increase_Count':int(increases.sum())}
            summaries.append(row)
            daily_exports.append(pd.DataFrame({
                'Ticker':ticker,'Strategy':name,'Date':df.index,
                'Close':df.Close.values,'Equity':df.Equity.values,
                'Stock_Weight':df.Stock_Weight.values,
                'Prior_Weight':prior_weight.values,
                'Missed_Upside_Contribution_Pp':(underweight*price_ret.clip(lower=0)*100).values,
                'Avoided_Downside_Contribution_Pp':(-underweight*price_ret.clip(upper=0)*100).values,
                'Fee_USD':df.Fee_USD.values}))
        print(f'{ticker}: 분석 완료')
    summary = pd.DataFrame(summaries)
    trades = pd.DataFrame(events)
    summary.to_csv(OUTPUT/'opportunity_cost_summary.csv',index=False,encoding='utf-8-sig')
    trades.to_csv(OUTPUT/'trade_events.csv',index=False,encoding='utf-8-sig')
    pd.concat(daily_exports,ignore_index=True).to_csv(OUTPUT/'daily_diagnostics.csv',index=False,encoding='utf-8-sig')
    print('\n=== 수익률 손실 원인 진단 ===')
    print(summary.to_string(index=False))
    print('\n※ Missed_Upside/Avoided_Downside는 일별 산술 기여도의 합으로 복리 초과수익과 같지 않습니다.')
    print('※ 거래 후 5/20/60일 수익률은 사후 진단용이며 매매 신호에 사용하지 않습니다.')
    print('※ Fee_Drag는 동일 전략을 수수료 0으로 재실행한 최종 자산과의 차이입니다.')
    print(f'\n저장 위치: {OUTPUT.resolve()}')

if __name__ == '__main__':
    main()
