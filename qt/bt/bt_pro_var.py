import sys
sys.path.insert(0, "bt")
from bt_pro import *

def states(fast, slow, confirm):
    cl = [tm[d][4] for d in days]
    ef, es = ema_series(cl, fast), ema_series(cl, slow)
    raw = [ef[i] > es[i] for i in range(len(days))]
    out, cur, run = {}, raw[0], 0
    for i, r in enumerate(raw):
        if r != cur:
            run += 1
            if run >= confirm: cur, run = r, 0
        else:
            run = 0
        out[days[i]] = cur
    return out

def sim(a, b, fast, slow, confirm, qty=2, tp=1.12):
    sig = states(fast, slow, confirm); ks = ("TQQQ", "SQQQ"); bars = {"TQQQ": tm, "SQQQ": sm}
    pos = {k: [0.0, 0.0] for k in ks}; real = {k: 0.0 for k in ks}
    buys = flips = tps = 0; maxinv = peak = mdd = 0.0; pnl = 0.0
    for d in days:
        if not (a <= d <= b): continue
        for k in ks:
            m = SPLIT[k].get(d)
            if m and pos[k][0]: pos[k][0] *= m; pos[k][1] /= m
        hit = False
        for k in ks:
            sh, av = pos[k]
            if sh > 0:
                _, o, h, lo, c = bars[k][d]; tgt = av * tp
                if h >= tgt:
                    real[k] += (max(tgt, o) - av) * sh; pos[k] = [0.0, 0.0]; tps += 1; hit = True
        if not hit:
            for k in ks:
                c = bars[k][d][4]; sh, av = pos[k]
                if (k == "TQQQ") == sig[d]:
                    pos[k] = [sh + qty, (av * sh + c * qty) / (sh + qty)]; buys += 1
                elif sh > 0:
                    real[k] += (c - av) * sh; pos[k] = [0.0, 0.0]; flips += 1
        maxinv = max(maxinv, sum(p[0] * p[1] for p in pos.values()))
        pnl = sum(real.values()) + sum((bars[k][d][4] - pos[k][1]) * pos[k][0] for k in ks)
        peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    return pnl, maxinv, mdd, buys, flips, tps

variants = [("기본 EMA5/10", 5, 10, 1), ("EMA10/20", 10, 20, 1), ("EMA5/10 + 이틀연속", 5, 10, 2), ("EMA10/20 + 이틀연속", 10, 20, 2)]
for lab, (a, b) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}.items():
    print("==", lab)
    for name, f, s, c in variants:
        p, mi, md, bu, fl, tp_ = sim(a, b, f, s, c)
        print(f"  {name}: 손익 ${p:,.0f} | 최대투입 ${mi:,.0f} | 수익률 {p/mi*100:.1f}% | MDD ${md:,.0f} | 매수 {bu} 전환매도 {fl} 익절 {tp_}")
