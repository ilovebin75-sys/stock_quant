
import pandas as pd
import numpy as np
import yfinance as yf
import matplotlib.pyplot as plt

from pathlib import Path
from ta.momentum import RSIIndicator
from ta.trend import MACD


# ==========================================
# 1. 기본 설정
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

DATA_DIR = BASE_DIR / "data"
RESULT_DIR = BASE_DIR / "backtest_results"

RESULT_DIR.mkdir(exist_ok=True)

STOCK_LIST = ["TSLA", "NVDA", "QQQ"]

INITIAL_CASH = 10000

# 편도 거래비용 0.1%
# 수수료 + 슬리피지를 합친 가정치
TRADING_COST = 0.001

TRADING_DAYS = 252


# ==========================================
# 2. 기술적 지표 계산
# ==========================================

def calculate_indicators(df):

    df = df.copy()

    df["MA5"] = df["Close"].rolling(5).mean()
    df["MA20"] = df["Close"].rolling(20).mean()
    df["MA60"] = df["Close"].rolling(60).mean()

    df["RSI"] = RSIIndicator(
        close=df["Close"],
        window=14
    ).rsi()

    macd = MACD(
        close=df["Close"],
        window_slow=26,
        window_fast=12,
        window_sign=9
    )

    df["MACD"] = macd.macd()
    df["MACD_SIGNAL"] = macd.macd_signal()

    return df


# ==========================================
# 3. 일별 매수 및 매도 점수 계산
# ==========================================

def calculate_daily_scores(df):

    df = df.copy()

    previous = df.shift(1)
    current = df

    buy = pd.Series(0, index=df.index, dtype=int)
    sell = pd.Series(0, index=df.index, dtype=int)

    # 매수 조건 1: 중기 상승 추세
    buy += (current["MA20"] > current["MA60"]).astype(int) * 2

    # 매수 조건 2: 골든크로스
    golden = (
        (previous["MA5"] <= previous["MA20"]) &
        (current["MA5"] > current["MA20"])
    )
    buy += golden.astype(int) * 2

    # 매수 조건 3: RSI 과매도 반등
    rsi_buy = (
        (previous["RSI"] <= 30) &
        (current["RSI"] > previous["RSI"])
    )
    buy += rsi_buy.astype(int) * 2

    # 매수 조건 4: RSI 강세
    buy += (current["RSI"] >= 50).astype(int)

    # 매수 조건 5: MACD 골든크로스
    macd_golden = (
        (previous["MACD"] <= previous["MACD_SIGNAL"]) &
        (current["MACD"] > current["MACD_SIGNAL"])
    )
    buy += macd_golden.astype(int) * 2

    # 매도 조건 1: 중기 하락 추세
    sell += (current["MA20"] < current["MA60"]).astype(int) * 2

    # 매도 조건 2: 데드크로스
    dead = (
        (previous["MA5"] >= previous["MA20"]) &
        (current["MA5"] < current["MA20"])
    )
    sell += dead.astype(int) * 2

    # 매도 조건 3: RSI 과매수 하락
    rsi_sell = (
        (previous["RSI"] >= 70) &
        (current["RSI"] < previous["RSI"])
    )
    sell += rsi_sell.astype(int)

    # 매도 조건 4: MACD 데드크로스
    macd_dead = (
        (previous["MACD"] >= previous["MACD_SIGNAL"]) &
        (current["MACD"] < current["MACD_SIGNAL"])
    )
    sell += macd_dead.astype(int) * 2

    df["BUY_SCORE"] = buy
    df["SELL_SCORE"] = sell

    return df


# ==========================================
# 4. 과거 매매 시뮬레이션
# ==========================================

def run_backtest(ticker):

    file_path = DATA_DIR / f"{ticker}.csv"

    if not file_path.exists():
        print(f"{ticker}: 데이터 파일 없음")
        return None

    df = pd.read_csv(
        file_path,
        index_col=0,
        parse_dates=True
    )

    df = df.sort_index()
    df = calculate_indicators(df)
    df = calculate_daily_scores(df)

    df = df.dropna(
        subset=["MA5", "MA20", "MA60", "RSI", "MACD", "MACD_SIGNAL"]
    ).copy()

    if len(df) < 100:
        print(f"{ticker}: 백테스팅 데이터 부족")
        return None

    # 포지션: 0 = 현금, 1 = 주식 보유
    position = 0
    positions = []

    for i in range(len(df)):

        buy_score = df["BUY_SCORE"].iloc[i]
        sell_score = df["SELL_SCORE"].iloc[i]

        # 매수 조건
        if buy_score >= 4 and buy_score > sell_score:
            position = 1

        # 매도 조건
        elif sell_score >= 4 and sell_score > buy_score:
            position = 0

        positions.append(position)

    df["Position"] = positions

    # 당일 종가에서 발생한 신호는 다음 거래일 수익부터 반영
    df["Daily_Return"] = df["Close"].pct_change().fillna(0)

    df["Strategy_Return"] = (
        df["Position"].shift(1).fillna(0) *
        df["Daily_Return"]
    )

    # 포지션 변경 시 거래비용 차감
    df["Turnover"] = df["Position"].diff().abs().fillna(
        df["Position"].iloc[0]
    )

    df["Trading_Fee"] = df["Turnover"] * TRADING_COST

    df["Net_Return"] = (
        df["Strategy_Return"] - df["Trading_Fee"]
    )

    # 전략 자산 곡선
    df["Equity"] = (
        1 + df["Net_Return"]
    ).cumprod() * INITIAL_CASH

    # 단순 보유 전략
    df["Buy_Hold"] = (
        1 + df["Daily_Return"]
    ).cumprod() * INITIAL_CASH

    return df


# ==========================================
# 5. 투자 성과 계산
# ==========================================

def calculate_metrics(df, strategy_name):

    returns = df["Net_Return"]

    equity = df["Equity"]

    total_return = (
        equity.iloc[-1] / INITIAL_CASH - 1
    ) * 100

    years = len(df) / TRADING_DAYS

    cagr = (
        (equity.iloc[-1] / INITIAL_CASH)
        ** (1 / years) - 1
    ) * 100

    drawdown = equity / equity.cummax() - 1

    mdd = drawdown.min() * 100

    volatility = returns.std() * np.sqrt(TRADING_DAYS) * 100

    sharpe = (
        returns.mean() / returns.std() * np.sqrt(TRADING_DAYS)
        if returns.std() != 0 else 0
    )

    # 거래 횟수와 승률 계산
    position = df["Position"]

    entry_indices = []
    trade_returns = []

    for i in range(len(position)):

        if i == 0:
            previous_position = 0
        else:
            previous_position = position.iloc[i - 1]

        current_position = position.iloc[i]

        if previous_position == 0 and current_position == 1:
            entry_indices.append(i)

        elif previous_position == 1 and current_position == 0:

            if entry_indices:
                entry = entry_indices.pop(0)

                entry_price = df["Close"].iloc[entry]
                exit_price = df["Close"].iloc[i]

                trade_return = (
                    exit_price / entry_price - 1
                ) - 2 * TRADING_COST

                trade_returns.append(trade_return)

    # 마지막까지 보유 중인 거래는 승률 계산에서 제외
    trade_count = len(trade_returns)

    win_rate = (
        sum(r > 0 for r in trade_returns) / trade_count * 100
        if trade_count > 0 else 0
    )

    return {
        "종목": strategy_name,
        "최종자산": round(equity.iloc[-1], 2),
        "누적수익률(%)": round(total_return, 2),
        "연평균수익률(%)": round(cagr, 2),
        "최대낙폭(%)": round(mdd, 2),
        "변동성(%)": round(volatility, 2),
        "샤프지수": round(sharpe, 2),
        "완료거래수": trade_count,
        "승률(%)": round(win_rate, 2)
    }


# ==========================================
# 6. S&P 500 ETF 데이터 수집
# ==========================================

def get_spy_data():

    print("\nSPY 벤치마크 데이터 수집 중...")

    df = yf.download(
        "SPY",
        period="5y",
        interval="1d",
        auto_adjust=True,
        progress=False
    )

    if df.empty:
        raise ValueError("SPY 데이터 수집 실패")

    # yfinance 컬럼 형태 정리
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.index = pd.to_datetime(df.index)

    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)

    return df[["Close"]].dropna()


# ==========================================
# 7. 결과 그래프
# ==========================================

def draw_chart(results):

    plt.figure(figsize=(13, 7))

    for ticker, df in results.items():

        plt.plot(
            df.index,
            df["Equity"],
            label=f"{ticker} Strategy"
        )

        plt.plot(
            df.index,
            df["Buy_Hold"],
            linestyle="--",
            alpha=0.6,
            label=f"{ticker} Buy & Hold"
        )

    plt.title("Quant Strategy Backtest")
    plt.xlabel("Date")
    plt.ylabel("Portfolio Value ($)")
    plt.legend()
    plt.grid(True)

    plt.tight_layout()

    plt.savefig(
        RESULT_DIR / "equity_curve.png",
        dpi=150
    )

    plt.close()


# ==========================================
# 8. 메인 실행
# ==========================================

def main():

    print("=" * 65)
    print("US STOCK QUANT BACKTEST")
    print("=" * 65)

    all_results = {}
    metrics = []

    for ticker in STOCK_LIST:

        print(f"\n[{ticker}] 백테스팅 실행 중...")

        df = run_backtest(ticker)

        if df is None:
            continue

        all_results[ticker] = df

        metrics.append(
            calculate_metrics(df, ticker + " 전략")
        )

        metrics.append(
            calculate_metrics(
                df.assign(
                    Net_Return=df["Daily_Return"],
                    Equity=df["Buy_Hold"],
                    Position=1
                ),
                ticker + " 단순보유"
            )
        )

        df.to_csv(
            RESULT_DIR / f"{ticker}_backtest.csv",
            encoding="utf-8-sig"
        )

    # SPY 벤치마크
    try:

        spy = get_spy_data()

        spy["Daily_Return"] = spy["Close"].pct_change().fillna(0)

        spy["Net_Return"] = spy["Daily_Return"]

        spy["Equity"] = (
            1 + spy["Net_Return"]
        ).cumprod() * INITIAL_CASH

        spy["Position"] = 1

        metrics.append(
            calculate_metrics(spy, "SPY 단순보유")
        )

    except Exception as e:
        print("SPY 분석 실패:", e)

    # 결과 저장
    if metrics:

        result_df = pd.DataFrame(metrics)

        result_df.to_csv(
            RESULT_DIR / "performance_summary.csv",
            index=False,
            encoding="utf-8-sig"
        )

        print("\n" + "=" * 90)
        print("최종 투자 성과 분석")
        print("=" * 90)

        print(result_df.to_string(index=False))

    draw_chart(all_results)

    print("\n백테스팅 완료!")
    print("결과 폴더:", RESULT_DIR)


if __name__ == "__main__":
    main()
