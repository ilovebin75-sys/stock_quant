import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

# ==============================
# 설정
# ==============================
STOCK_LIST = ["TSLA", "NVDA", "QQQ"]
INITIAL_CASH = 10_000
TRADING_COST = 0.001       # 매수/매도 각각 0.1%
TRADING_DAYS = 252
DATA_DIR = "data"
OUTPUT_DIR = "backtest_trend_results"


def load_price(ticker):
    path = os.path.join(DATA_DIR, f"{ticker}.csv")
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"{path} 파일이 없습니다. stock_data.py를 먼저 실행해 주세요."
        )

    df = pd.read_csv(path, index_col=0, parse_dates=True)

    # yfinance 버전에 따라 컬럼이 MultiIndex로 저장된 경우 처리
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    if "Close" not in df.columns:
        raise ValueError(f"{ticker}: CSV에 Close 컬럼이 없습니다.")

    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["Close"] = pd.to_numeric(df["Close"], errors="coerce")
    df = df.dropna(subset=["Close"])
    return df


def add_indicators(df):
    df = df.copy()
    close = df["Close"]

    # 기존 전략에 사용한 지표
    df["MA5"] = close.rolling(5).mean()
    df["MA20"] = close.rolling(20).mean()
    df["MA60"] = close.rolling(60).mean()

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    df["RSI"] = 100 - (100 / (1 + rs))

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_Signal"] = df["MACD"].ewm(span=9, adjust=False).mean()

    # 추세추종 전략에 사용할 장기 이동평균선
    df["MA50"] = close.rolling(50).mean()
    df["MA200"] = close.rolling(200).mean()
    return df


def original_signal(df):
    """기존 MA5/20/60 + RSI + MACD 점수 전략을 재현."""
    buy_score = pd.Series(0, index=df.index, dtype=float)
    sell_score = pd.Series(0, index=df.index, dtype=float)

    buy_score += (df["MA20"] > df["MA60"]) * 2
    buy_score += (
        (df["MA5"] > df["MA20"]) &
        (df["MA5"].shift(1) <= df["MA20"].shift(1))
    ) * 2
    buy_score += ((df["RSI"].shift(1) <= 30) & (df["RSI"] > df["RSI"].shift(1))) * 2
    buy_score += (df["RSI"] >= 50) * 1
    buy_score += (
        (df["MACD"] > df["MACD_Signal"]) &
        (df["MACD"].shift(1) <= df["MACD_Signal"].shift(1))
    ) * 2

    sell_score += (df["MA20"] < df["MA60"]) * 2
    sell_score += (
        (df["MA5"] < df["MA20"]) &
        (df["MA5"].shift(1) >= df["MA20"].shift(1))
    ) * 2
    sell_score += ((df["RSI"].shift(1) >= 70) & (df["RSI"] < df["RSI"].shift(1))) * 1
    sell_score += (
        (df["MACD"] < df["MACD_Signal"]) &
        (df["MACD"].shift(1) >= df["MACD_Signal"].shift(1))
    ) * 2

    # 중립일은 NaN으로 두어 직전 보유 상태를 유지
    signal = pd.Series(np.nan, index=df.index, dtype=float)
    signal[(buy_score >= 4) & (buy_score > sell_score)] = 1.0
    # 매도 후보가 되면 현금화
    signal[(sell_score >= 4) & (sell_score > buy_score)] = 0.0

    # 매수 후 매도 신호가 나올 때까지 보유
    position = signal.copy()
    # 신호가 없는 날은 직전 보유상태 유지. 초기 상태는 현금
    position = position.ffill().fillna(0.0)
    return position


def trend_signal(df):
    """
    전략 B: 추세추종
    - 종가가 200일선 위이고 50일선도 200일선 위면 보유
    - 종가가 200일선 아래로 내려가면 현금화
    """
    is_uptrend = (df["Close"] > df["MA200"]) & (df["MA50"] > df["MA200"])
    return is_uptrend.astype(float)


def run_backtest(df, target_position):
    result = df.copy()
    result["Daily_Return"] = result["Close"].pct_change().fillna(0)

    # 당일 종가로 확인한 신호는 다음 거래일부터 수익률에 반영
    result["Position"] = target_position.shift(1).fillna(0.0)
    result["Turnover"] = result["Position"].diff().abs()
    if len(result):
        result.iloc[0, result.columns.get_loc("Turnover")] = abs(result["Position"].iloc[0])

    result["Net_Return"] = (
        result["Position"] * result["Daily_Return"]
        - result["Turnover"] * TRADING_COST
    )
    result["Equity"] = INITIAL_CASH * (1 + result["Net_Return"]).cumprod()
    result["Buy_Hold"] = INITIAL_CASH * (1 + result["Daily_Return"]).cumprod()
    return result


def calculate_metrics(result, ticker, strategy_name):
    equity = result["Equity"].dropna()
    if len(equity) < 2:
        return None

    daily = result.loc[equity.index, "Net_Return"]
    years = len(daily) / TRADING_DAYS
    total_return = (equity.iloc[-1] / INITIAL_CASH - 1) * 100
    cagr = ((equity.iloc[-1] / INITIAL_CASH) ** (1 / years) - 1) * 100 if years > 0 else 0

    running_max = equity.cummax()
    drawdown = equity / running_max - 1
    mdd = drawdown.min() * 100

    volatility = daily.std(ddof=1) * np.sqrt(TRADING_DAYS) * 100
    sharpe = (
        daily.mean() / daily.std(ddof=1) * np.sqrt(TRADING_DAYS)
        if daily.std(ddof=1) > 0 else 0
    )

    pos = result["Position"]
    entries = list(result.index[(pos.shift(1).fillna(0) == 0) & (pos == 1)])
    exits = list(result.index[(pos.shift(1).fillna(0) == 1) & (pos == 0)])

    trade_returns = []
    exit_idx = 0
    for entry in entries:
        while exit_idx < len(exits) and exits[exit_idx] <= entry:
            exit_idx += 1
        if exit_idx < len(exits):
            exit_date = exits[exit_idx]
            entry_price = result.loc[entry, "Close"]
            exit_price = result.loc[exit_date, "Close"]
            trade_returns.append((exit_price / entry_price - 1 - 2 * TRADING_COST) * 100)
            exit_idx += 1

    win_rate = (
        sum(x > 0 for x in trade_returns) / len(trade_returns) * 100
        if trade_returns else 0
    )

    return {
        "종목": ticker,
        "전략": strategy_name,
        "최종자산": round(equity.iloc[-1], 2),
        "누적수익률(%)": round(total_return, 2),
        "연평균수익률(%)": round(cagr, 2),
        "최대낙폭(%)": round(mdd, 2),
        "변동성(%)": round(volatility, 2),
        "샤프지수": round(sharpe, 2),
        "완료거래수": len(trade_returns),
        "승률(%)": round(win_rate, 2),
    }


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    all_metrics = []
    chart_data = {}

    for ticker in STOCK_LIST:
        df = add_indicators(load_price(ticker))

        # 세 전략 모두 동일한 200일 이동평균선 계산 이후 구간으로 비교
        df = df.dropna(subset=["MA200", "MA50", "RSI", "MACD_Signal"]).copy()
        if len(df) < 30:
            print(f"{ticker}: 분석 데이터가 부족해 건너뜁니다.")
            continue

        strategies = {
            "기존 점수전략": original_signal(df),
            "전략 B 추세추종": trend_signal(df),
        }

        results_for_ticker = {}
        for name, target in strategies.items():
            bt = run_backtest(df, target)
            all_metrics.append(calculate_metrics(bt, ticker, name))
            results_for_ticker[name] = bt["Equity"]

        # 같은 기간의 단순보유 성과
        buy_hold = INITIAL_CASH * (1 + df["Close"].pct_change().fillna(0)).cumprod()
        bh_result = pd.DataFrame(index=df.index)
        bh_result["Equity"] = buy_hold
        bh_result["Net_Return"] = df["Close"].pct_change().fillna(0)
        bh_result["Position"] = 1.0
        all_metrics.append(calculate_metrics(bh_result, ticker, "단순 매수후보유"))
        results_for_ticker["단순 매수후보유"] = buy_hold

        chart_data[ticker] = results_for_ticker

        # 종목별 상세 결과 저장
        detail = df.copy()
        for name, target in strategies.items():
            bt = run_backtest(df, target)
            safe_name = "original" if name == "기존 점수전략" else "trend"
            detail[f"{safe_name}_position"] = bt["Position"]
            detail[f"{safe_name}_equity"] = bt["Equity"]
        detail["buy_hold_equity"] = buy_hold
        detail.to_csv(os.path.join(OUTPUT_DIR, f"{ticker}_comparison.csv"))

        print(f"{ticker}: 완료 ({df.index[0].date()} ~ {df.index[-1].date()})")

    summary = pd.DataFrame([x for x in all_metrics if x is not None])
    summary.to_csv(os.path.join(OUTPUT_DIR, "performance_comparison.csv"), index=False, encoding="utf-8-sig")
    print("\n===== 전략별 성과 비교 =====")
    print(summary.to_string(index=False))

    # 종목별 그래프
    for ticker, series_dict in chart_data.items():
        plt.figure(figsize=(12, 6))
        for name, series in series_dict.items():
            plt.plot(series.index, series.values, label=name)
        plt.title(f"{ticker} - Strategy Comparison")
        plt.xlabel("Date")
        plt.ylabel("Portfolio Value ($)")
        plt.legend()
        plt.grid(True, alpha=0.3)
        plt.tight_layout()
        plt.savefig(os.path.join(OUTPUT_DIR, f"{ticker}_comparison.png"), dpi=150)
        plt.close()

    print(f"\n결과 저장 위치: {OUTPUT_DIR}/")
    print("※ 과거 데이터 기반 시뮬레이션이며 미래 수익을 보장하지 않습니다.")


if __name__ == "__main__":
    main()
