import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

STOCK_LIST = ["TSLA", "NVDA", "QQQ"]
INITIAL_CASH = 10_000
TRADING_COST = 0.001  # 매수/매도 각각 0.1%
TRADING_DAYS = 252
DATA_DIR = "data"
OUTPUT_DIR = "backtest_staged_results"


def load_price(ticker):
    path = os.path.join(DATA_DIR, f"{ticker}.csv")
    if not os.path.exists(path):
        raise FileNotFoundError(f"{path} 파일이 없습니다. data 폴더를 확인하세요.")

    df = pd.read_csv(path, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    if "Close" not in df.columns:
        raise ValueError(f"{ticker}: Close 컬럼이 없습니다.")

    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["Close"] = pd.to_numeric(df["Close"], errors="coerce")
    return df.dropna(subset=["Close"])


def add_indicators(df):
    df = df.copy()
    df["MA50"] = df["Close"].rolling(50).mean()
    df["MA200"] = df["Close"].rolling(200).mean()
    return df


def strategy_b(df):
    # 추세가 강할 때만 100% 투자
    return ((df["Close"] > df["MA200"]) & (df["MA50"] > df["MA200"])).astype(float)


def strategy_c_staged(df):
    """
    전략 C: 추세 강도에 따른 단계별 투자
    - 종가 <= MA200: 현금 100%
    - 종가 > MA200, MA50 <= MA200: 주식 50%
    - 종가 > MA200, MA50 > MA200: 주식 100%
    """
    weight = pd.Series(0.0, index=df.index)
    above_long_ma = df["Close"] > df["MA200"]
    strong_trend = above_long_ma & (df["MA50"] > df["MA200"])

    weight.loc[above_long_ma] = 0.5
    weight.loc[strong_trend] = 1.0
    return weight


def run_backtest(df, target_weight):
    result = df.copy()
    result["Daily_Return"] = result["Close"].pct_change().fillna(0)

    # 오늘 종가로 확인한 목표 비중은 다음 거래일부터 적용
    result["Target_Weight"] = target_weight
    result["Position"] = result["Target_Weight"].shift(1).fillna(0.0)
    result["Turnover"] = result["Position"].diff().abs()
    if len(result):
        result.iloc[0, result.columns.get_loc("Turnover")] = abs(result["Position"].iloc[0])

    result["Net_Return"] = (
        result["Position"] * result["Daily_Return"]
        - result["Turnover"] * TRADING_COST
    )
    result["Equity"] = INITIAL_CASH * (1 + result["Net_Return"]).cumprod()
    return result


def metrics(bt, ticker, name):
    equity = bt["Equity"].dropna()
    daily = bt.loc[equity.index, "Net_Return"]
    if len(daily) < 2:
        return None

    years = len(daily) / TRADING_DAYS
    final_value = float(equity.iloc[-1])
    total_return = (final_value / INITIAL_CASH - 1) * 100
    cagr = ((final_value / INITIAL_CASH) ** (1 / years) - 1) * 100 if years else 0

    mdd = ((equity / equity.cummax()) - 1).min() * 100
    volatility = daily.std(ddof=1) * np.sqrt(TRADING_DAYS) * 100
    sharpe = (
        daily.mean() / daily.std(ddof=1) * np.sqrt(TRADING_DAYS)
        if daily.std(ddof=1) > 0 else 0
    )

    return {
        "종목": ticker,
        "전략": name,
        "최종자산($)": round(final_value, 2),
        "누적수익률(%)": round(total_return, 2),
        "연평균수익률(%)": round(cagr, 2),
        "최대낙폭(%)": round(mdd, 2),
        "변동성(%)": round(volatility, 2),
        "샤프지수": round(sharpe, 2),
        "평균주식비중(%)": round(bt["Position"].mean() * 100, 1),
        "매매회전율(누적)": round(bt["Turnover"].sum(), 2),
    }


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    rows = []

    for ticker in STOCK_LIST:
        df = add_indicators(load_price(ticker))
        df = df.dropna(subset=["MA50", "MA200"]).copy()
        if len(df) < 30:
            print(f"{ticker}: 데이터 부족으로 건너뜁니다.")
            continue

        weights = {
            "전략 B 추세추종": strategy_b(df),
            "전략 C 단계별 투자": strategy_c_staged(df),
        }

        # 동일한 분석기간의 단순 보유 기준
        daily_return = df["Close"].pct_change().fillna(0)
        buy_hold = pd.DataFrame(index=df.index)
        buy_hold["Daily_Return"] = daily_return
        buy_hold["Position"] = 1.0
        buy_hold["Turnover"] = 0.0
        buy_hold["Net_Return"] = daily_return
        buy_hold["Equity"] = INITIAL_CASH * (1 + daily_return).cumprod()

        chart = pd.DataFrame(index=df.index)
        chart["단순 보유"] = buy_hold["Equity"]
        detail = df.copy()

        rows.append(metrics(buy_hold, ticker, "단순 매수후보유"))

        for name, weight in weights.items():
            bt = run_backtest(df, weight)
            rows.append(metrics(bt, ticker, name))
            chart[name] = bt["Equity"]
            short = "B" if name.startswith("전략 B") else "C"
            detail[f"{short}_목표비중"] = bt["Target_Weight"]
            detail[f"{short}_실제비중"] = bt["Position"]
            detail[f"{short}_자산"] = bt["Equity"]

        detail["단순보유_자산"] = buy_hold["Equity"]
        detail.to_csv(
            os.path.join(OUTPUT_DIR, f"{ticker}_staged_detail.csv"),
            encoding="utf-8-sig"
        )

        plt.figure(figsize=(12, 6))
        for col in chart.columns:
            plt.plot(chart.index, chart[col], label=col)
        plt.title(f"{ticker} - Buy & Hold vs Trend Strategies")
        plt.xlabel("Date")
        plt.ylabel("Portfolio Value ($)")
        plt.legend()
        plt.grid(True, alpha=0.3)
        plt.tight_layout()
        plt.savefig(os.path.join(OUTPUT_DIR, f"{ticker}_staged.png"), dpi=150)
        plt.close()

        print(f"{ticker}: 완료 ({df.index[0].date()} ~ {df.index[-1].date()})")

    summary = pd.DataFrame([r for r in rows if r is not None])
    summary.to_csv(
        os.path.join(OUTPUT_DIR, "staged_performance_summary.csv"),
        index=False,
        encoding="utf-8-sig"
    )
    print("\n===== 단계별 투자 전략 비교 =====")
    print(summary.to_string(index=False))
    print(f"\n결과 저장 위치: {OUTPUT_DIR}/")
    print("※ 과거 데이터 기반 시뮬레이션이며 미래 수익을 보장하지 않습니다.")


if __name__ == "__main__":
    main()
