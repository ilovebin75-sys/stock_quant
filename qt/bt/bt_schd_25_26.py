"""SCHD 전략(schd.py) 연도별 백테스트: 실전과 같은 회차 계산(schd.replay) + 전량 청산 X(EMA20>EMA60 이고 종가<EMA20 이면 종가x0.97 매도).
가정: 시초가 매수(시가), 수수료 0.25%, 수량표 기본값(골든 8,4,2,1,1,1,1,1 / 데드 1,2,4,8, 0선 필터 daily_or_weekly add), 배당 미반영(가격 수익만).
매도 후에는 그 다음 크로스(골든/데드)부터 1회차로 다시 시작. 사용: python -m qt.bt.bt_schd_25_26"""
import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits
from qt.strategies.schd import DEFAULT_DEAD, DEFAULT_GOLDEN, macd_flags, replay, zero_flags

FEE, XMULT = 0.0025, 0.97


def ema_list(v, n):
    a, out, e = 2 / (n + 1), [], None
    for x in v:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def simulate(bars, start, end, exit_on=True):
    bars = [b for b in bars if b["d"] <= end]
    days = [b["d"].strftime("%Y%m%d") for b in bars]
    closes = [D(str(b["c"])) for b in bars]
    opens = [float(b["o"]) for b in bars]
    cf = [float(c) for c in closes]
    e20, e60 = ema_list(cf, 20), ema_list(cf, 60)
    flags = macd_flags(closes)
    bz = zero_flags(days, closes, flags, "daily_or_weekly")
    s0 = start.strftime("%Y%m%d")
    sells = set()
    for _ in range(300):
        st = replay(days, flags, s0, lambda d: True, DEFAULT_GOLDEN, DEFAULT_DEAD, "golden_cross", 0, 0, bz, "add", sell_days=sells)
        buys = {d: q for d, ev, n, q in st["log"] if ev == "FILL"}
        sh, new = 0, None
        for i, d in enumerate(days):
            if d < s0:
                continue
            sh += buys.get(d, 0)
            if d in sells:
                sh = 0
            elif exit_on and sh > 0 and e20[i] > e60[i] and cf[i] < e20[i]:
                new = d
                break
        if new is None:
            break
        sells.add(new)
    # 계좌 계산
    sh, cost, real, total_buy, peak, nbuy, nsell = 0, 0.0, 0.0, 0.0, 0.0, 0, 0
    series = []
    for i, d in enumerate(days):
        if d < s0:
            continue
        q = buys.get(d, 0)
        if q:
            amt = opens[i] * q * (1 + FEE); sh += q; cost += amt; total_buy += amt; nbuy += 1
        if d in sells and sh > 0:
            px = cf[i] * XMULT; real += px * sh * (1 - FEE) - cost; sh, cost = 0, 0.0; nsell += 1
        peak = max(peak, cost)
        series.append(real + sh * cf[i] - cost)
    pnl = series[-1]
    pk, mdd = float("-inf"), 0.0
    for p in series:
        pk = max(pk, p); mdd = max(mdd, pk - p)
    first = next(i for i, d in enumerate(days) if d >= s0)
    return dict(pnl=pnl, peak=peak, total_buy=total_buy, ret=pnl / peak if peak else 0, mdd=mdd, nbuy=nbuy, nsell=nsell, sh=sh,
                avg=(cost / sh if sh else 0), bh=cf[-1] / opens[first] - 1, start_day=st["start_day"], last=days[-1])


if __name__ == "__main__":
    bars, splits = adjust_splits(load_bars(Path(__file__).resolve().parents[1] / "schd_daily.json"))
    print("분할", [(str(d), str(m)) for d, m in splits], "| 데이터", bars[0]["d"], "~", bars[-1]["d"])
    for lab, s, e in (("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026(~12/4)", date(2026, 1, 1), date(2026, 12, 31)),
                      ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))):
        print("==", lab)
        for name, on in (("청산 있음(기본)", True), ("청산 없음", False)):
            r = simulate(bars, s, e, on)
            print(f"{name:12s} 시작 {r['start_day']} 손익${r['pnl']:7.0f} 최대투입${r['peak']:7.0f} 총매수${r['total_buy']:7.0f} 수익률{r['ret']*100:6.1f}% MDD${r['mdd']:6.0f} "
                  f"매수{r['nbuy']}회 청산{r['nsell']}회 끝보유{r['sh']}주(평단${r['avg']:.2f}) | 가격 그냥보유 {r['bh']*100:.1f}%")
