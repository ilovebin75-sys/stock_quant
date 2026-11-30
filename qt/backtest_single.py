"""개별 종목 x 공개 퀀트전략 비교 백테스트 (qt 보조 스크립트, 주문 없음, 실매매 미적용).

전략(모두 종가 신호 -> lag 일 뒤 종가 체결, 비중 0~1, 나머지는 현금(SGOV 근사)):
  BH        : 보유
  SMA200    : 종가 > 200일선(±2% 완충) 일 때만 보유                (Faber 2007 류 추세추종)
  GC50/200  : 50일선 > 200일선 일 때만 보유                         (골든/데드크로스)
  TSMOM     : 월말에 12-1개월 수익률 > 0 이면 다음 달 보유          (Moskowitz-Ooi-Pedersen 2012)
  VOL30     : 비중 = min(1, 30% / 최근20일 변동성)                  (Moreira-Muir 2017 변동성 관리)
  RSI2      : 200일선 위 + RSI(2)<10 매수, 종가>5일선 매도          (Connors 단기 평균회귀)
  TREND+VOL : SMA200 필터 x VOL30                                   (추세 + 변동성 결합)

데이터: core_turbo_results/daily_<T>_BUY_HOLD.csv (2021-08~, 종가), data/SCHD.csv (2011~, 수정종가),
        qld_daily.csv 로 합성한 QQQ (2010~, qt.backtest_trend 와 동일 방식)
실행:  cd ~/stock_quant && python3 -m qt.backtest_single [--lag 1] [--fee 0.0025]
"""
import argparse
import json
import os

import numpy as np
import pandas as pd

from .backtest_trend import RF, TD, build_assets, load

TICKERS = ["AAPL", "AMZN", "AVGO", "BRK-B", "GOOGL", "LLY", "META", "MSFT", "NVDA", "TSLA", "QQQM"]


def rsi(px, n):
    d = px.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def hysteresis(px, ref, buf):
    out, on = [], False
    for p, s in zip(px, ref):
        if np.isnan(s):
            out.append(np.nan)
            continue
        if not on and p > s * (1 + buf):
            on = True
        elif on and p < s * (1 - buf):
            on = False
        out.append(1.0 if on else 0.0)
    return pd.Series(out, index=px.index)


def vol_weight(px, tv=0.30, band=0.10):
    vol = np.log(px).diff().rolling(20).std() * np.sqrt(TD)
    raw = (tv / vol).clip(0, 1)
    out, cur = [], np.nan
    for e in raw:
        if np.isnan(e):
            out.append(np.nan)
            continue
        if np.isnan(cur) or abs(e - cur) >= band:
            cur = round(e * 10) / 10
        out.append(cur)
    return pd.Series(out, index=px.index)


def weights(px):
    sma200, sma50, sma5 = px.rolling(200).mean(), px.rolling(50).mean(), px.rolling(5).mean()
    w = {"BH": pd.Series(1.0, index=px.index)}
    w["SMA200"] = hysteresis(px, sma200, 0.02)
    w["GC50/200"] = (sma50 > sma200).astype(float).where(sma200.notna())
    mom = px.shift(21) / px.shift(252) - 1                              # 12-1개월 모멘텀
    me = px.groupby([px.index.year, px.index.month]).tail(1).index      # 월말에만 결정
    ts = pd.Series(np.nan, index=px.index)
    ts.loc[me] = (mom.loc[me] > 0).astype(float).where(mom.loc[me].notna())
    w["TSMOM"] = ts.ffill()
    w["VOL30"] = vol_weight(px)
    r2 = rsi(px, 2)
    pos, on = [], False
    for i in range(len(px)):
        if np.isnan(sma200.iloc[i]):
            pos.append(np.nan)
            continue
        if not on and px.iloc[i] > sma200.iloc[i] and r2.iloc[i] < 10:
            on = True
        elif on and px.iloc[i] > sma5.iloc[i]:
            on = False
        pos.append(1.0 if on else 0.0)
    w["RSI2"] = pd.Series(pos, index=px.index)
    w["TREND+VOL"] = w["SMA200"] * w["VOL30"]
    start = sma200.first_valid_index()
    s252 = px.index[min(252, len(px) - 1)]
    start = max(start, s252)                                            # 모든 전략 같은 시작일
    return {k: v.loc[start:] for k, v in w.items()}


def backtest(ret, w, rf_d, lag, fee):
    w = w.shift(lag)
    held = w.shift(1).dropna()
    r = held * ret.reindex(held.index) + (1 - held) * rf_d.reindex(held.index)
    turn = w.diff().abs().reindex(held.index).fillna(0)
    return r - turn * fee, held, turn


def metrics(r, rf_d, held, turn):
    eq = (1 + r).cumprod()
    yrs = len(r) / TD
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    mdd = (eq / eq.cummax() - 1).min()
    sh = (r - rf_d.reindex(r.index)).mean() / r.std() * np.sqrt(TD)
    return {"CAGR": cagr, "MDD": mdd, "Sharpe": sh, "Calmar": cagr / abs(mdd),
            "Exposure": float(held.mean()), "Trades/yr": float((turn > 0).sum() / yrs)}


def rf_series(idx):
    return pd.Series([(RF.get(d.year, 3.8) - 0.09) / 100 / TD for d in idx], index=idx)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.path.expanduser("~/stock_quant"))
    ap.add_argument("--lag", type=int, default=1)
    ap.add_argument("--fee", type=float, default=0.0025)
    ap.add_argument("--out", default="single_results")
    a = ap.parse_args()
    out = os.path.join(a.base, a.out)
    os.makedirs(out, exist_ok=True)

    series = {}
    for t in TICKERS:
        p = os.path.join(a.base, "core_turbo_results", f"daily_{t}_BUY_HOLD.csv")
        if os.path.exists(p):
            series[t] = pd.read_csv(p, parse_dates=["Date"]).set_index("Date")["Close"].sort_index()
    schd = pd.read_csv(os.path.join(a.base, "data", "SCHD.csv"))
    schd["Date"] = pd.to_datetime(schd["Date"].str[:10])
    series["SCHD(2011~)"] = schd.set_index("Date")["Adj Close"].sort_index()
    qld, qqq = load(a.base)
    assets, _, _ = build_assets(qld, qqq)
    series["QQQ합성(2010~)"] = (1 + assets["QQQ"]).cumprod()

    rows = []
    for t, px in series.items():
        px = px[~px.index.duplicated()].dropna()
        ret = px.pct_change()
        rf_d = rf_series(px.index)
        for name, w in weights(px).items():
            r, held, turn = backtest(ret, w, rf_d, a.lag, 0 if name == "BH" else a.fee)
            rows.append({"종목": t, "전략": name, "시작": str(r.index[0].date()), "끝": str(r.index[-1].date()),
                         **metrics(r, rf_d, held, turn)})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "all.csv"), index=False, encoding="utf-8-sig")

    # 전략별 '여러 종목에서 꾸준한가' 집계 (보유 대비 차이)
    bh = df[df["전략"] == "BH"].set_index("종목")
    agg = []
    for name, g in df[df["전략"] != "BH"].groupby("전략"):
        g = g.set_index("종목")
        d_sh = g["Sharpe"] - bh.loc[g.index, "Sharpe"]
        d_mdd = g["MDD"] - bh.loc[g.index, "MDD"]                        # + 면 낙폭 개선
        d_cagr = g["CAGR"] - bh.loc[g.index, "CAGR"]
        agg.append({"전략": name, "샤프개선_종목수": f"{int((d_sh > 0).sum())}/{len(g)}",
                    "샤프차_중앙": d_sh.median(), "MDD개선_중앙(%p)": d_mdd.median() * 100,
                    "CAGR차_중앙(%p)": d_cagr.median() * 100, "노출_평균": g["Exposure"].mean(),
                    "매매/년_평균": g["Trades/yr"].mean()})
    agg = pd.DataFrame(agg).sort_values("샤프차_중앙", ascending=False)
    agg.to_csv(os.path.join(out, "by_strategy.csv"), index=False, encoding="utf-8-sig")

    pd.set_option("display.width", 220)
    show = df.copy()
    for c in ("CAGR", "MDD", "Exposure"):
        show[c] = (show[c] * 100).round(1)
    print(agg.round(2).to_string(index=False))
    print()
    print(show.drop(columns=["시작", "끝"]).round(2).to_string(index=False))
    print(json.dumps({t: [str(s.index[0].date()), str(s.index[-1].date())] for t, s in series.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
