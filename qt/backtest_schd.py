#!/usr/bin/env python3
"""SCHD 전략 백테스트: 실전과 같은 회차 계산(qt.strategies.schd.replay)을 그대로 쓴다.

데이터 (~/stock_quant 에서, yfinance):
  python3 -c "import yfinance as yf; yf.Ticker('SCHD').history(period='max', auto_adjust=False).to_csv('data/SCHD.csv')"
실행:
  $PY -m qt.backtest_schd --data data/SCHD.csv [--start 20120101] [--fee 0.0025] [--div-tax 0.15]
  (키움 일봉 json 도 가능하지만 2024-10 3:1 액면분할 이전 구간은 미수정이라 결과가 틀어짐)

가정: 주문은 항상 그날 시가에 체결(시초가 매수), 현금 충분, 수수료 fee(기본 0.25%).
배당: CSV 에 Dividends 열이 있으면 배당락일 보유주식 x 주당배당 x (1-세율) 을 '현금'으로 받는다(재투자 안 함).
비교:
  - 같은 돈 매일 균등: 전략이 쓴 총액을 같은 기간 거래일 수로 나눠 매일 시가 매수(소수점 주 허용)
  - 같은 돈 첫날 일시: 전략 총액을 시작일에 한 번에 매수
"""
import argparse
import csv
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .strategies.schd import (DEFAULT_DEAD, DEFAULT_DEAD_TAIL, DEFAULT_GOLDEN, DEFAULT_GOLDEN_TAIL, macd_flags, replay,
                               zero_flags)

D = Decimal


def load(path):
    p = Path(path)
    bars = {}
    if p.suffix.lower() == ".csv":
        for r in csv.DictReader(p.open()):
            if not r.get("Open") or not r.get("Close"):
                continue
            d = datetime.strptime(r["Date"][:10], "%Y-%m-%d").strftime("%Y%m%d")
            bars[d] = (D(r["Open"]), D(r["Close"]), D(r.get("Dividends") or "0"))
    else:
        raw = json.loads(p.read_text())
        rows = raw["result_list"] if isinstance(raw, dict) else raw
        f = lambda v: D(str(v).replace(",", "").strip().lstrip("+-"))
        for r in rows:
            bars[str(r["dt"]).strip()] = (f(r["open_pric"]), f(r["cur_prc"]), D(0))
    days = sorted(bars)
    return days, [bars[d][0] for d in days], [bars[d][1] for d in days], [bars[d][2] for d in days]


def xirr(flows):
    """flows: [(YYYYMMDD, amount)] 연환산 내부수익률 (이분법). 해가 없으면 None."""
    if not flows or all(a >= 0 for _, a in flows) or all(a <= 0 for _, a in flows):
        return None
    t = [datetime.strptime(d, "%Y%m%d") for d, _ in flows]
    f = lambda r: sum(float(a) / (1 + r) ** ((ti - t[0]).days / 365.0) for ti, (_, a) in zip(t, flows))
    lo, hi = -0.99, 10.0
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if f(lo) * f(mid) <= 0 else (mid, hi)
    return (lo + hi) / 2


def run(days, opens, closes, divs, start, params, fee=D("0"), div_tax=D("0.15")):
    flags = macd_flags(closes, int(params.get("macd_fast", 12)), int(params.get("macd_slow", 26)),
                       int(params.get("macd_signal", 9)))
    bz = zero_flags(days, closes, flags, params.get("dead_zero_filter", "daily_or_weekly"),
                    int(params.get("macd_fast", 12)), int(params.get("macd_slow", 26)))
    st = replay(days, flags, start, lambda d: True,
                params.get("golden_qty", DEFAULT_GOLDEN), params.get("dead_qty", DEFAULT_DEAD),
                params.get("start_on", "golden_cross"),
                int(params.get("golden_tail_qty", DEFAULT_GOLDEN_TAIL)), int(params.get("dead_tail_qty", DEFAULT_DEAD_TAIL)),
                bz, params.get("dead_zero_mode", "add"))
    buy_on = {d: (n, q) for d, ev, n, q in st["log"] if ev == "FILL"}
    first = next((i for i, d in enumerate(days) if d >= start), len(days))
    shares, cost, div_cash, buys, yearly, flows = 0, D(0), D(0), [], {}, []
    mdd, mdd_day = D(0), None
    golden_usd = dead_usd = D(0)
    for i in range(first, len(days)):
        d = days[i]
        if divs[i] > 0 and shares:
            div_cash += divs[i] * shares * (1 - div_tax)
        if d in buy_on:
            n, q = buy_on[d]
            amt = opens[i] * q * (1 + fee)
            shares += q; cost += amt
            buys.append((d, n, q, opens[i])); flows.append((d, -amt))
            y = yearly.setdefault(d[:4], {"buys": 0, "shares": 0, "usd": D(0)})
            y["buys"] += 1; y["shares"] += q; y["usd"] += amt
            if flags[i - 1][2]:                               # 전날 종가 신호가 골든이었으면 골든 구간 매수
                golden_usd += amt
            else:
                dead_usd += amt
        if shares:
            gain = closes[i] * shares / cost - 1              # 그날 평가수익률 (배당 제외)
            if gain < mdd:
                mdd, mdd_day = gain, d                        # 최대 평가손실률 = 가장 나빴던 날의 평가수익률
    val = closes[-1] * shares
    flows_end = flows + [(days[-1], val + div_cash)]
    # 비교 1: 같은 돈 매일 균등 (소수점 주)
    n_days = len(days) - first
    per = cost / n_days if n_days else D(0)
    eq_sh = sum(per / opens[i] for i in range(first, len(days)))
    eq_div = D(0); run_sh = D(0)
    for i in range(first, len(days)):
        if divs[i] > 0:
            eq_div += divs[i] * run_sh * (1 - div_tax)
        run_sh += per / opens[i]
    eq_val = eq_sh * closes[-1]
    eq_flows = [(days[i], -per) for i in range(first, len(days))] + [(days[-1], eq_val + eq_div)]
    # 비교 2: 같은 돈 첫날 일시
    ls_sh = cost / opens[first] if first < len(days) else D(0)
    ls_div = sum(divs[i] * ls_sh * (1 - div_tax) for i in range(first + 1, len(days)))
    ls_val = ls_sh * closes[-1]
    crosses = sum(1 for d, e, n, q in st["log"] if e.startswith("CLOSE") and n == 1)
    return {"shares": shares, "invested": cost, "value": val, "div": div_cash,
            "avg": (cost / shares) if shares else D(0), "buys": buys, "yearly": yearly, "last_state": st,
            "last_close": closes[-1], "mdd": mdd, "mdd_day": mdd_day, "xirr": xirr(flows_end),
            "golden_usd": golden_usd, "dead_usd": dead_usd, "crosses": crosses, "start": days[first] if first < len(days) else None,
            "eq": {"value": eq_val, "div": eq_div, "xirr": xirr(eq_flows), "avg": cost / eq_sh if eq_sh else D(0)},
            "ls": {"value": ls_val, "div": ls_div, "price": opens[first] if first < len(days) else None}}


def pct(x):
    return "-" if x is None else f"{float(x):+.2%}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="SCHD MACD 골든/데드크로스 회차 매수 백테스트")
    ap.add_argument("--data", required=True)
    ap.add_argument("--start", default=None, help="YYYYMMDD (기본: 데이터 60번째 봉, MACD 안정화)")
    ap.add_argument("--fee", default="0.0025")
    ap.add_argument("--div-tax", default="0.15", help="배당 원천징수율 (기본 15%%)")
    ap.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    a = ap.parse_args(argv)
    days, opens, closes, divs = load(a.data)
    for i in range(1, len(closes)):
        if abs(closes[i] / closes[i - 1] - 1) > D("0.25"):
            print(f"[경고] {days[i]} 하루 변동 {float(closes[i] / closes[i - 1] - 1):+.0%} — 액면분할 미반영 데이터일 수 있음")
    try:
        params = json.loads(Path(a.config).expanduser().read_text())["strategies"]["schd"]["params"]
    except Exception:
        params = {}
    start = a.start or days[min(60, len(days) - 1)]
    r = run(days, opens, closes, divs, start, params, D(a.fee), D(a.div_tax))
    inv = r["invested"]
    tot = r["value"] + r["div"]
    print(f"기간 {r['start']} ~ {days[-1]}  (거래일 {len(days) - days.index(r['start'])}일, 크로스 {r['crosses']}회)")
    print(f"[전략] 매수 {len(r['buys'])}회 / {r['shares']}주 / 투입 ${inv:,.2f} / 평단 ${r['avg']:.2f} (마지막 종가 ${r['last_close']:.2f})")
    print(f"       평가 ${r['value']:,.2f} + 배당(세후 현금) ${r['div']:,.2f} = ${tot:,.2f}")
    print(f"       총수익률 {pct(tot / inv - 1 if inv else None)} (배당 제외 {pct(r['value'] / inv - 1 if inv else None)})"
          f" / 연환산(XIRR) {pct(r['xirr'])} / 최대 평가손실률 {pct(r['mdd'])} ({r['mdd_day']})")
    print(f"       골든크로스 구간 매수 ${r['golden_usd']:,.0f} ({pct(r['golden_usd'] / inv if inv else None)[1:]})"
          f" / 데드크로스 구간 매수 ${r['dead_usd']:,.0f} ({pct(r['dead_usd'] / inv if inv else None)[1:]})")
    e, l = r["eq"], r["ls"]
    print(f"[비교] 같은 돈 매일 균등: 평단 ${e['avg']:.2f}, 평가+배당 ${e['value'] + e['div']:,.2f}"
          f" ({pct((e['value'] + e['div']) / inv - 1 if inv else None)}), XIRR {pct(e['xirr'])}")
    print(f"[비교] 같은 돈 첫날 일시: 매수가 ${l['price']:.2f}, 평가+배당 ${l['value'] + l['div']:,.2f}"
          f" ({pct((l['value'] + l['div']) / inv - 1 if inv else None)})")
    print("연도별 매수:")
    for y, v in sorted(r["yearly"].items()):
        print(f"  {y}: {v['buys']:3d}회 {v['shares']:5d}주 ${v['usd']:>10,.2f}  평균단가 ${v['usd'] / v['shares']:.2f}")
    st = r["last_state"]
    name = "대기(회차 0)" if not st["started"] else ("골든크로스" if st["golden"] else "데드크로스")
    print(f"마지막 상태: {name} {st['n']}회차, 다음 거래일 주문 {st['next_qty']}주")


if __name__ == "__main__":
    main()
