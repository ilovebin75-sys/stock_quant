#!/usr/bin/env python3
"""QLD 형식 전략(청산 50% + 매도1·2·3)의 익절 배수를 바꿔 가며 년도별 성과를 비교 (읽기 전용, 주문 없음).
  python3 -m qt.bt.bt_qldform_tp_sweep --data qt/tsll_daily.json --budget 2500000 --start 2023-01-01 --end 2026-12-31
각 익절 배수마다 '기준(매도1·2·3 없음)'과 '매도1·2·3 있음'을 년도별/전체로 보여 준다 (손익$, 수익률%, 최대낙폭$)."""
import argparse
from datetime import date
from pathlib import Path

from qt.bt.bt_tp_sweep import adjust_splits
from qt.bt.bt_tqqq_partial_sell import load_bars, run

TPS = [1.05, 1.08, 1.10, 1.12, 1.15, 1.20, 1.25, 1.30, 1.40, 1.50, 9.99]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--start", default="2023-01-02")
    ap.add_argument("--end", default="2026-12-31")
    ap.add_argument("--budget", type=float, default=2500000)
    ap.add_argument("--tps", default=",".join(str(t) for t in TPS))
    a = ap.parse_args()
    bars, splits = adjust_splits(load_bars(a.data))
    s0, e0 = date.fromisoformat(a.start), date.fromisoformat(a.end)
    years = sorted({b["d"].year for b in bars if s0 <= b["d"] <= e0})
    periods = [(str(y), max(s0, date(y, 1, 1)), min(e0, date(y, 12, 31))) for y in years] + [("전체", s0, e0)]
    print("데이터", bars[0]["d"], "~", bars[-1]["d"], len(bars), "일 / 분할", splits, "/ 1회 예산(원)", int(a.budget), "(익절 9.99 = 익절 없음)")
    for label, kw in (("매도1·2·3 있음", dict(x_mode="half", p_rules=("P1", "P2", "P3"))), ("매도1·2·3 없음", dict(x_mode="half", p_rules=()))):
        print(f"\n===== {label} — 칸: 손익$ / 수익률% / 최대낙폭$ =====")
        print(f"{'익절':>6}" + "".join(f"{lab:>26}" for lab, _, _ in periods))
        for tp in [float(x) for x in a.tps.split(",")]:
            cells = []
            for lab, s, e in periods:
                r = run(bars, s, e, a.budget, tp=(None if tp >= 9 else tp), **kw)
                cells.append(f"{r['pnl']:>8.0f}/{r['ret']*100:>6.1f}/{r['mdd']:>8.0f}")
            print(f"{tp:>6}" + "".join(f"{c:>26}" for c in cells))
        print(f"\n----- {label} — 발동 횟수: 익절(S) / 청산(X)" + (" / 매도1·2·3(P1+P2+P3)" if kw["p_rules"] else "") + " -----")
        print(f"{'익절':>6}" + "".join(f"{lab:>26}" for lab, _, _ in periods))
        for tp in [float(x) for x in a.tps.split(",")]:
            cells = []
            for lab, s, e in periods:
                c = run(bars, s, e, a.budget, tp=(None if tp >= 9 else tp), **kw)["cnt"]
                cells.append(f"S{c['S']} X{c['X']}" + (f" P{c['P1']+c['P2']+c['P3']}({c['P1']}/{c['P2']}/{c['P3']})" if kw["p_rules"] else ""))
            print(f"{tp:>6}" + "".join(f"{c:>26}" for c in cells))


if __name__ == "__main__":
    main()
