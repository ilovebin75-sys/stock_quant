"""전환 전략(TQQQ+SQQQ 한 몸) 연도별 + 종목별 내역."""
import sys
sys.path.insert(0, "bt")
from bt_pro import *

def run2(start, end, qty=2, fast=5, slow=10, tp=1.12):
    cl = [tm[d][4] for d in days]
    ef, es = ema_series(cl, fast), ema_series(cl, slow)
    sig = {d: ef[i] > es[i] for i, d in enumerate(days)}
    ks = ("TQQQ", "SQQQ"); bars = {"TQQQ": tm, "SQQQ": sm}
    pos = {k: [0.0, 0.0] for k in ks}
    st = {k: dict(real=0.0, buys=0, flips=0, tps=0, maxinv=0.0) for k in ks}
    tot_peak = tot_mdd = 0.0; tot_maxinv = 0.0
    for d in days:
        if not (start <= d <= end): continue
        for k in ks:
            m = SPLIT[k].get(d)
            if m and pos[k][0]: pos[k][0] *= m; pos[k][1] /= m
        hit = False
        for k in ks:
            sh, av = pos[k]
            if sh > 0:
                _, o, h, lo, c = bars[k][d]; tgt = av * tp
                if h >= tgt:
                    px = max(tgt, o); st[k]["real"] += (px - av) * sh; pos[k] = [0.0, 0.0]; st[k]["tps"] += 1; hit = True
        if not hit:
            for k in ks:
                c = bars[k][d][4]; sh, av = pos[k]
                if (k == "TQQQ") == sig[d]:
                    pos[k] = [sh + qty, (av * sh + c * qty) / (sh + qty)]; st[k]["buys"] += 1
                elif sh > 0:
                    st[k]["real"] += (c - av) * sh; pos[k] = [0.0, 0.0]; st[k]["flips"] += 1
        for k in ks: st[k]["maxinv"] = max(st[k]["maxinv"], pos[k][0] * pos[k][1])
        tot_maxinv = max(tot_maxinv, sum(p[0] * p[1] for p in pos.values()))
        pnl = sum(st[k]["real"] + (bars[k][d][4] - pos[k][1]) * pos[k][0] for k in ks if True)
        tot_peak = max(tot_peak, pnl); tot_mdd = max(tot_mdd, tot_peak - pnl)
    for k in ks:
        st[k]["pnl"] = st[k]["real"] + (bars[k][end if end in bars[k] else days[-1]][4] - pos[k][1]) * pos[k][0]
    return st, pnl, tot_maxinv, tot_mdd, pos

for lab, (a, b) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231")}.items():
    st, pnl, mi, mdd, pos = run2(a, b)
    print(f"== {lab} 합계: 손익 ${pnl:,.0f} | 최대투입 ${mi:,.0f} | 수익률 {pnl/mi*100:.1f}% | MDD ${mdd:,.0f}")
    for k, v in st.items():
        print(f"   {k}: 손익 ${v['pnl']:,.0f} (실현 ${v['real']:,.0f}) | 최대투입 ${v['maxinv']:,.0f} | 매수 {v['buys']} 전환매도 {v['flips']} 익절 {v['tps']}")
    print("   기말 보유:", {k: (round(p[0], 2), round(p[1], 2)) for k, p in pos.items()})
