#!/usr/bin/env python3
"""VIX 분할매수 전략(sso_vix/upro_vix 와 같은 규칙) 사이클·연도별 손익 백테스트 (읽기 전용).
규칙: 일봉 종가 VIX 가 20/25/30 이상이면 그 단계 100만원어치 매수(하루 최대 1회, 같은 날 여러 단계에 닿으면 가장 높은 단계 슬롯으로 1회, 이하 단계 소진),
VIX <= 15 이면 전량 청산. 정수 주수, 환율 1450 고정, 배당/수수료/슬리피지 제외. 체결: lag0=신호일 종가, lag1=다음 거래일 종가.
사용 (~/stock_quant 에서): python3 qt/bt/bt_vix_cycles.py UPRO|SSO [시작일 2025-01-01]   (UPRO 는 먼저 fetch_upro.py)"""
import csv, sys
from pathlib import Path

D = Path(__file__).resolve().parent
sym = (sys.argv[1] if len(sys.argv) > 1 else "SSO").upper()
start = sys.argv[2] if len(sys.argv) > 2 else "2025-01-01"
FX, BUDGET = 1450, 1_000_000
TIERS = (20, 25, 30); EXIT = float(sys.argv[3]) if len(sys.argv) > 3 else 15
v = {r["date"]: float(r["vix_close"]) for r in csv.DictReader(open(D / "vix_daily.csv"))}
s = {r["date"]: float(r["close"]) for r in csv.DictReader(open(D / ({"SSO": "sso_long.csv", "UPRO": "upro_long.csv"}[sym])))}
days = sorted(set(v) & set(s))


def run(lag):
    sh, cost, bought, first, cycles, ev = 0, 0.0, set(), None, [], []
    for i, d0 in enumerate(days):
        if d0 < start or i + lag >= len(days):
            continue
        sig, d, px = v[d0], days[i + lag], s[days[i + lag]]
        if sh > 0 and sig <= EXIT:
            cycles.append({"first": first, "exit": d, "cost": cost, "pnl": sh * px - cost, "sh": sh}); ev.append((d, "SELL", sh, px, sig))
            sh, cost, bought, first = 0, 0.0, set(), None
        elif sig > EXIT:
            hit = [k for k, t in enumerate(TIERS, 1) if sig >= t and k not in bought]
            if hit:
                q = int(BUDGET / FX // px)
                if q >= 1:
                    sh += q; cost += q * px; first = first or d; ev.append((d, f"BUY T{max(hit)}", q, px, sig))
                bought |= set(range(1, max(hit) + 1))
    last = s[days[-1]]
    return cycles, ev, sh, cost, sh * last - cost, last


print(f"[{sym}] {start} ~ {days[-1]}  단계예산 {BUDGET:,}원, 환율 {FX}, 최대투입 {len(TIERS) * BUDGET:,}원")
for lag, name in ((0, "신호일 종가 체결"), (1, "다음 거래일 종가 체결")):
    cycles, ev, sh, cost, mtm, last = run(lag)
    print(f"\n== {name} ==")
    for e in ev:
        print(f"  {e[0]} {e[1]:8} {e[2]:>4}주 @{e[3]:.2f} (VIX {e[4]:.1f})")
    for k, c in enumerate(cycles, 1):
        print(f"  사이클{k}: {c['first']} ~ {c['exit']}  수익률 {c['pnl'] / c['cost']:+.1%}  손익 ${c['pnl']:,.0f}")
    if sh:
        print(f"  진행 중: {sh}주 평단 {cost / sh:.2f} 현재 {last:.2f}  평가손익 ${mtm:,.0f}")
    for y in ("2025", "2026"):
        r = sum(c["pnl"] for c in cycles if c["exit"].startswith(y)); m = mtm if y == "2026" else 0
        print(f"  {y}년: 실현 ${r:,.0f} + 평가 ${m:,.0f} = ${r + m:,.0f} (약 {(r + m) * FX / 1e4:,.0f}만원, 300만원 대비 {(r + m) * FX / 3e6:+.1%})")
    tot = sum(c["pnl"] for c in cycles) + mtm
    print(f"  합계: ${tot:,.0f} (약 {tot * FX / 1e4:,.0f}만원, 300만원 대비 {tot * FX / 3e6:+.1%})")
