#!/usr/bin/env python3
"""sso_vix/upro_vix 월별 손익(월말 평가 기준, 신호일 종가 체결). 사용: python3 qt/bt/bt_vix_monthly.py SSO|UPRO"""
import csv, sys
from pathlib import Path
D = Path(__file__).resolve().parent
sym = sys.argv[1].upper(); FX, B = 1450, 1_000_000
v = {r["date"]: float(r["vix_close"]) for r in csv.DictReader(open(D/"vix_daily.csv"))}
s = {r["date"]: float(r["close"]) for r in csv.DictReader(open(D/{"SSO":"sso_long.csv","UPRO":"upro_long.csv"}[sym]))}
days = sorted(d for d in set(v)&set(s) if d >= "2024-12-01")
sh = 0; cost = 0.0; bought = set(); real = 0.0; eq = {}
for d in days:
    sig, px = v[d], s[d]
    if d >= "2025-01-01":
        if sh and sig <= 15:
            real += sh*px - cost; sh, cost, bought = 0, 0.0, set()
        elif sig > 15:
            hit = [k for k, t in enumerate((20,25,30),1) if sig >= t and k not in bought]
            if hit:
                q = int(B/FX//px)
                if q >= 1: sh += q; cost += q*px
                bought |= set(range(1, max(hit)+1))
    eq[d] = real + (sh*px - cost if sh else 0)
months = {}
for d in days:
    if d >= "2025-01-01": months[d[:7]] = eq[d]
prev = 0; out = {}
for m in sorted(months): out[m] = months[m]-prev; prev = months[m]
for m, x in out.items(): print(m, round(x*FX/1e4,1))
for y in ("2025","2026"): print("Y", y, round(sum(x for m,x in out.items() if m.startswith(y))*FX/1e4,1))
