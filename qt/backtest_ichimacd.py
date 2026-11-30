#!/usr/bin/env python3
"""일목균형표 + MACD 전략 백테스트: 실전과 같은 조건 계산(qt.strategies.ichimacd.conditions)을 그대로 쓴다.

데이터: yfinance CSV (Date, Open, High, Low, Close 열) 예) data/QQQ.csv, qld_daily.csv
실행:
  $PY -m qt.backtest_ichimacd --data data/QQQ.csv                 # 규칙 변형 비교표
  $PY -m qt.backtest_ichimacd --data qld_daily.csv --start 20120101 --fee 0.0025
가정: 종가 신호 -> 다음 거래일 시가 체결, 보유 0주일 때 전액 매수(소수점 주 허용, 복리), 매도는 전량(또는 절반) 시가,
      수수료 fee(편도, 기본 0.25%). 현금 이자 없음. 세금/환율 미반영.
"""
import argparse
import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .strategies.ichimacd import conditions, entry_ok, exit_hit

D = Decimal

VARIANTS = {
    # 이름: (entry_require, exit_any, half_on)
    "MACD 단독 (골든 매수/데드 매도)":            (["macd_golden"], ["macd_dead"], None),
    "일목 단독 (구름위+전환>=기준 / 구름하단 이탈)": (["above_cloud", "tk_bull"], ["below_cloud"], None),
    "A 기본: 4조건 매수 / 기준선 이탈 매도":       (["macd_golden", "above_cloud", "tk_bull", "chikou"], ["below_kijun"], None),
    "B: 4조건 매수 / MACD 데드 매도":            (["macd_golden", "above_cloud", "tk_bull", "chikou"], ["macd_dead"], None),
    "C: 4조건 매수 / 구름 하단 이탈 매도":         (["macd_golden", "above_cloud", "tk_bull", "chikou"], ["below_cloud"], None),
    "D: 4조건 / 데드 절반 + 기준선 이탈 전량":      (["macd_golden", "above_cloud", "tk_bull", "chikou"], ["below_kijun"], "macd_dead"),
    "E: 4조건 / 데드 절반 + 구름 이탈 전량":       (["macd_golden", "above_cloud", "tk_bull", "chikou"], ["below_cloud"], "macd_dead"),
    "F: 2조건(골든+구름위) / 기준선 이탈":         (["macd_golden", "above_cloud"], ["below_kijun"], None),
}


def load(path):
    rows = list(csv.DictReader(Path(path).open(encoding="utf-8-sig")))
    bars = {}
    for r in rows:
        try:
            d = datetime.strptime(r["Date"][:10], "%Y-%m-%d").strftime("%Y%m%d")
            o, h, l, c = (D(r[k]) for k in ("Open", "High", "Low", "Close"))
        except Exception:
            continue
        if o > 0 and l > 0 and h >= l:
            bars[d] = (o, h, l, c)
    days = sorted(bars)
    return days, *([bars[d][k] for d in days] for k in range(4))


def run(days, o, h, l, c, entry, exits, half_on=None, start="00000000", fee=D("0.0025"), params=None, cash_yield=D("0")):
    cond = conditions(h, l, c, params)
    first = next(i for i, d in enumerate(days) if d >= start and cond[i] is not None)
    cash, sh, half_done = D(1), D(0), False
    eq_peak, mdd, trades, wins, entry_cost, held_days = D(1), D(0), 0, 0, D(0), 0
    pending = None
    curve = []
    for i in range(first, len(days)):
        if pending:                                           # 어제 종가 신호 -> 오늘 시가 체결
            kind = pending
            if kind == "BUY" and sh == 0:
                sh = cash * (1 - fee) / o[i]; entry_cost = cash; cash = D(0); half_done = False; trades += 1
            elif kind in ("SELL", "HALF") and sh > 0:
                q = sh if kind == "SELL" else sh / 2
                cash += q * o[i] * (1 - fee); sh -= q
                if kind == "HALF":
                    half_done = True
                if sh == 0:
                    wins += cash > entry_cost
            pending = None
        cash *= 1 + cash_yield / 252                          # 현금 대기 중 이자 (SGOV 등 가정, 기본 0)
        eq = cash + sh * c[i]
        eq_peak = max(eq_peak, eq); mdd = max(mdd, 1 - eq / eq_peak)
        held_days += sh > 0
        curve.append((days[i], eq))
        x = cond[i]
        if sh > 0:
            if exit_hit(x, exits):
                pending = "SELL"
            elif half_on and x and x[half_on] and not half_done:
                pending = "HALF"
        elif entry_ok(x, entry):
            pending = "BUY"
    eq = cash + sh * c[-1]
    yrs = (datetime.strptime(days[-1], "%Y%m%d") - datetime.strptime(days[first], "%Y%m%d")).days / 365.25
    return {"from": days[first], "to": days[-1], "total": float(eq - 1), "cagr": float(eq) ** (1 / yrs) - 1,
            "mdd": float(mdd), "trades": trades, "win": (wins / trades) if trades else 0,
            "exposure": held_days / (len(days) - first), "curve": curve}


def buy_hold(days, o, c, first_day):
    i0 = days.index(first_day)
    eq_peak, mdd, eq = D(0), D(0), D(1)
    for i in range(i0, len(days)):
        eq = c[i] / o[i0]
        eq_peak = max(eq_peak, eq); mdd = max(mdd, 1 - eq / eq_peak)
    yrs = (datetime.strptime(days[-1], "%Y%m%d") - datetime.strptime(first_day, "%Y%m%d")).days / 365.25
    return {"total": float(eq - 1), "cagr": float(eq) ** (1 / yrs) - 1, "mdd": float(mdd)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--start", default="00000000")
    ap.add_argument("--fee", default="0.0025")
    ap.add_argument("--cash-yield", default="0", help="현금 대기 연이율 (예 0.04)")
    a = ap.parse_args()
    days, o, h, l, c = load(a.data)
    res = {k: run(days, o, h, l, c, *v, start=a.start, fee=D(a.fee), cash_yield=D(a.cash_yield)) for k, v in VARIANTS.items()}
    f = next(iter(res.values()))["from"]
    bh = buy_hold(days, o, c, f)
    print(f"{Path(a.data).name}  {f} ~ {days[-1]}  (수수료 편도 {float(a.fee)*100:.2f}%, 현금이자 연 {float(a.cash_yield)*100:.1f}%)")
    print(f"{'규칙':<40}{'누적':>9}{'CAGR':>8}{'MDD':>8}{'거래':>6}{'승률':>7}{'보유비중':>8}")
    print(f"{'매수 후 보유':<40}{bh['total']*100:>8.1f}%{bh['cagr']*100:>7.1f}%{bh['mdd']*100:>7.1f}%")
    for k, r in res.items():
        print(f"{k:<40}{r['total']*100:>8.1f}%{r['cagr']*100:>7.1f}%{r['mdd']*100:>7.1f}%{r['trades']:>6}"
              f"{r['win']*100:>6.0f}%{r['exposure']*100:>7.0f}%")


if __name__ == "__main__":
    main()
