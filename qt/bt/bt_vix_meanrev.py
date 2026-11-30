#!/usr/bin/env python3
"""VIX 평균회귀 백테스트 (읽기 전용): VIX 종가 >= 진입기준 이면 SSO 매수, VIX 종가 <= 청산기준 이면 매도.
조건: 신호 당일 종가 체결, 수수료/세금/슬리피지 없음, 현금 수익률 0, 보유 중 추가매수 없음(전량 1회 진입/청산), 수정종가(배당 반영) 사용.
산출: 연평균 수익률(CAGR), MDD, 승률, 평균 보유기간(거래일/달력일), 거래 수, 시장 노출 비율. 비교용 SSO 단순 보유.
사용: python qt/bt/bt_vix_meanrev.py [시작일 YYYY-MM-DD]"""
import csv, sys
from datetime import date
from pathlib import Path

D = Path(__file__).resolve().parent
ENTRIES, EXITS = (20, 25, 30, 35, 40), (15, 18, 20)


def load():
    v = {r["date"]: float(r["vix_close"]) for r in csv.DictReader(open(D / "vix_daily.csv"))}
    s = {r["date"]: float(r["adj_close"]) for r in csv.DictReader(open(D / "sso_long.csv"))}
    days = sorted(set(v) & set(s))
    return days, [v[d] for d in days], [s[d] for d in days]


def run(days, vix, px, entry, exit_):
    eq, pos, ent, trades, expo = 1.0, False, None, [], 0
    curve = []
    for i in range(len(days)):
        if i and pos:
            eq *= px[i] / px[i - 1]; expo += 1                       # 전일 종가 보유분의 오늘 수익
        if not pos and vix[i] >= entry:
            pos, ent = True, i
        elif pos and vix[i] <= exit_:
            trades.append((ent, i, px[i] / px[ent] - 1)); pos = False
        curve.append(eq)
    open_tr = (ent, len(days) - 1, px[-1] / px[ent] - 1) if pos else None
    return curve, trades, open_tr, expo


def stats(days, curve, trades, open_tr, expo):
    y = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days / 365.25
    cagr = curve[-1] ** (1 / y) - 1
    peak, mdd = 1.0, 0.0
    for c in curve:
        peak = max(peak, c); mdd = min(mdd, c / peak - 1)
    n = len(trades)
    win = sum(1 for t in trades if t[2] > 0) / n if n else float("nan")
    hd = [t[1] - t[0] for t in trades]
    cd = [(date.fromisoformat(days[t[1]]) - date.fromisoformat(days[t[0]])).days for t in trades]
    return {"CAGR": cagr, "MDD": mdd, "win": win, "n": n, "avg_td": sum(hd) / n if n else float("nan"),
            "avg_cd": sum(cd) / n if n else float("nan"), "expo": expo / (len(days) - 1), "final": curve[-1], "open": open_tr}


def main():
    days, vix, px = load()
    start = sys.argv[1] if len(sys.argv) > 1 else days[0]
    k = next(i for i, d in enumerate(days) if d >= start)
    days, vix, px = days[k:], vix[k:], px[k:]
    print(f"기간 {days[0]} ~ {days[-1]} ({len(days)}거래일), VIX 최고 {max(vix):.1f}\n")
    bh = [p / px[0] for p in px]
    b = stats(days, bh, [], None, len(days) - 1)
    print(f"[SSO 단순 보유] CAGR {b['CAGR']:.1%}  MDD {b['MDD']:.1%}\n")
    print(f"{'진입':>4}{'청산':>5}{'CAGR':>8}{'MDD':>8}{'승률':>7}{'거래':>5}{'평균보유(거래일)':>14}{'(달력일)':>9}{'노출':>7}{'누적':>8}")
    for e in ENTRIES:
        for x in EXITS:
            r = stats(days, *run(days, vix, px, e, x))
            op = " *보유중" if r["open"] else ""
            print(f"{e:>4}{x:>5}{r['CAGR']:>8.1%}{r['MDD']:>8.1%}{r['win']:>7.0%}{r['n']:>5}{r['avg_td']:>14.1f}{r['avg_cd']:>9.0f}{r['expo']:>7.0%}{r['final']:>8.2f}{op}")
    print("\n* 보유중 = 마지막 날 청산 기준에 못 미쳐 아직 열려 있는 포지션 (승률/평균보유는 청산된 거래만, CAGR/MDD 에는 평가손익 포함)")


main()
