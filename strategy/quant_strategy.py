
import pandas as pd
from pathlib import Path
from ta.momentum import RSIIndicator
from ta.trend import MACD


# ==========================================
# 1. 기본 설정
# ==========================================

BASE_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = BASE_DIR / "data"
RESULT_DIR = BASE_DIR / "strategy"

RESULT_DIR.mkdir(exist_ok=True)

STOCK_LIST = ["TSLA", "NVDA", "QQQ"]


# ==========================================
# 2. 기술적 지표 계산
# ==========================================

def calculate_indicators(df):

    df = df.copy()

    # 이동평균선
    df["MA5"] = df["Close"].rolling(5).mean()
    df["MA20"] = df["Close"].rolling(20).mean()
    df["MA60"] = df["Close"].rolling(60).mean()

    # RSI
    rsi = RSIIndicator(
        close=df["Close"],
        window=14
    )

    df["RSI"] = rsi.rsi()

    # MACD
    macd = MACD(
        close=df["Close"],
        window_slow=26,
        window_fast=12,
        window_sign=9
    )

    df["MACD"] = macd.macd()
    df["MACD_SIGNAL"] = macd.macd_signal()
    df["MACD_HIST"] = macd.macd_diff()

    return df


# ==========================================
# 3. 매수 및 매도 점수 계산
# ==========================================

def calculate_signals(df):

    df = df.copy()

    # 직전 거래일 데이터
    previous = df.iloc[-2]

    # 현재 가장 최근 데이터
    current = df.iloc[-1]

    buy_score = 0
    sell_score = 0

    # ------------------------------
    # 매수 조건 1: 중기 상승 추세
    # ------------------------------

    if current["MA20"] > current["MA60"]:
        buy_score += 2

    # ------------------------------
    # 매수 조건 2: 골든크로스
    # ------------------------------

    if (
        previous["MA5"] <= previous["MA20"]
        and current["MA5"] > current["MA20"]
    ):
        buy_score += 2

    # ------------------------------
    # 매수 조건 3: RSI 과매도 반등
    # ------------------------------

    if (
        previous["RSI"] <= 30
        and current["RSI"] > previous["RSI"]
    ):
        buy_score += 2

    # ------------------------------
    # 매수 조건 4: RSI 강세
    # ------------------------------

    if current["RSI"] >= 50:
        buy_score += 1

    # ------------------------------
    # 매수 조건 5: MACD 골든크로스
    # ------------------------------

    if (
        previous["MACD"] <= previous["MACD_SIGNAL"]
        and current["MACD"] > current["MACD_SIGNAL"]
    ):
        buy_score += 2

    # ==============================
    # 매도 조건
    # ==============================

    # 매도 조건 1: 중기 하락 추세
    if current["MA20"] < current["MA60"]:
        sell_score += 2

    # 매도 조건 2: 데드크로스
    if (
        previous["MA5"] >= previous["MA20"]
        and current["MA5"] < current["MA20"]
    ):
        sell_score += 2

    # 매도 조건 3: RSI 과매수 하락
    if (
        previous["RSI"] >= 70
        and current["RSI"] < previous["RSI"]
    ):
        sell_score += 1

    # 매도 조건 4: MACD 데드크로스
    if (
        previous["MACD"] >= previous["MACD_SIGNAL"]
        and current["MACD"] < current["MACD_SIGNAL"]
    ):
        sell_score += 2

    # ==============================
    # 최종 판단
    # ==============================

    if buy_score >= 4 and buy_score > sell_score:
        signal = "BUY_CANDIDATE"

    elif sell_score >= 4 and sell_score > buy_score:
        signal = "SELL_CANDIDATE"

    else:
        signal = "HOLD"

    return {
        "date": df.index[-1],
        "close": round(float(current["Close"]), 2),
        "MA5": round(float(current["MA5"]), 2),
        "MA20": round(float(current["MA20"]), 2),
        "MA60": round(float(current["MA60"]), 2),
        "RSI": round(float(current["RSI"]), 2),
        "MACD": round(float(current["MACD"]), 3),
        "buy_score": buy_score,
        "sell_score": sell_score,
        "signal": signal
    }


# ==========================================
# 4. 종목별 분석
# ==========================================

def analyze_stock(ticker):

    file_path = DATA_DIR / f"{ticker}.csv"

    if not file_path.exists():
        print(f"{ticker}: 데이터 파일이 없습니다.")
        return None

    df = pd.read_csv(
        file_path,
        index_col=0,
        parse_dates=True
    )

    df = df.sort_index()

    if len(df) < 100:
        print(f"{ticker}: 분석 데이터가 부족합니다.")
        return None

    # 지표 계산
    df = calculate_indicators(df)

    # 지표 데이터 저장
    output_path = RESULT_DIR / f"{ticker}_analysis.csv"
    df.to_csv(output_path, encoding="utf-8-sig")

    # 최신 데이터 분석
    result = calculate_signals(df)

    result["ticker"] = ticker

    return result


# ==========================================
# 5. 전체 종목 분석 및 결과 저장
# ==========================================

def main():

    print("\n" + "=" * 55)
    print("MY QUANT TRADING STRATEGY")
    print("=" * 55)

    results = []

    for ticker in STOCK_LIST:

        print(f"\n[{ticker}] 분석 중...")

        try:
            result = analyze_stock(ticker)

            if result is not None:
                results.append(result)

        except Exception as e:
            print(f"{ticker} 분석 오류: {e}")

    if not results:
        print("\n분석할 데이터가 없습니다.")
        return

    result_df = pd.DataFrame(results)

    # 결과 파일 저장
    result_path = RESULT_DIR / "signal_results.csv"

    result_df.to_csv(
        result_path,
        index=False,
        encoding="utf-8-sig"
    )

    # 최종 결과 출력
    print("\n" + "=" * 75)
    print("퀀트 투자 분석 결과")
    print("=" * 75)

    print(
        result_df[
            [
                "ticker",
                "close",
                "RSI",
                "buy_score",
                "sell_score",
                "signal"
            ]
        ].to_string(index=False)
    )

    print("\n분석 완료!")
    print(f"결과 저장 위치: {result_path}")


if __name__ == "__main__":
    main()
