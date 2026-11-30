
import pandas as pd

# 테슬라 데이터 불러오기
df = pd.read_csv(
    "data/TSLA.csv",
    index_col=0,
    parse_dates=True
)

print("===== 테슬라 주가 데이터 =====")

print("\n데이터 상위 5개")
print(df.head())

print("\n데이터 하위 5개")
print(df.tail())

print("\n데이터 전체 정보")
print(df.info())

print("\n평균 종가")
print(round(df["Close"].mean(), 2))

print("\n최고 종가")
print(round(df["Close"].max(), 2))

print("\n최저 종가")
print(round(df["Close"].min(), 2))
