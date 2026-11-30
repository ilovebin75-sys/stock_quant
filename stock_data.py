
import yfinance as yf
import pandas as pd
from pathlib import Path
from datetime import datetime

# =====================================
# 1. 기본 설정
# =====================================

STOCK_LIST = {
    "TSLA": "테슬라",
    "NVDA": "엔비디아",
    "QQQ": "나스닥 ETF"
}

PERIOD = "5y"
INTERVAL = "1d"

# 데이터 저장 폴더
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)


# =====================================
# 2. 주가 데이터 수집 함수
# =====================================

def get_stock_data(ticker):

    print(f"\n[{ticker}] 주가 데이터 수집 중...")

    stock = yf.Ticker(ticker)

    df = stock.history(
        period=PERIOD,
        interval=INTERVAL,
        auto_adjust=True
    )

    if df.empty:
        print(f"{ticker}: 데이터 수집 실패")
        return None

    # 시간대 정보 제거
    df.index = df.index.tz_localize(None)

    # 필요한 컬럼만 선택
    df = df[
        ["Open", "High", "Low", "Close", "Volume"]
    ]

    # 소수점 정리
    price_columns = ["Open", "High", "Low", "Close"]
    df[price_columns] = df[price_columns].round(2)

    print(f"{ticker}: {len(df)}개 데이터 수집 완료")

    return df


# =====================================
# 3. CSV 파일 저장 함수
# =====================================

def save_stock_data(ticker, df):

    file_path = DATA_DIR / f"{ticker}.csv"

    df.to_csv(file_path, encoding="utf-8-sig")

    print(f"파일 저장 완료: {file_path}")


# =====================================
# 4. 전체 종목 데이터 수집
# =====================================

def main():

    print("=" * 45)
    print("미국 주식 퀀트 데이터 수집 시스템")
    print("=" * 45)

    for ticker, name in STOCK_LIST.items():

        print(f"\n종목명: {name}")

        df = get_stock_data(ticker)

        if df is not None:

            save_stock_data(ticker, df)

            print("\n최근 주가 데이터:")
            print(df.tail(5))

    print("\n" + "=" * 45)
    print("전체 데이터 수집 작업 종료")
    print("실행 시간:", datetime.now())
    print("=" * 45)


if __name__ == "__main__":
    main()
