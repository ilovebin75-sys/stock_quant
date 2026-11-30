"""롱+인버스 비중 조절(EMA 간격) 백테스트. 읽기 전용, 설정/전략 파일 변경 없음.
매일 예산 B(달러, ₩25만≒$178)를 비중 w(롱)/1-w(인버스)로 나눠 종가 매수(소수 주 허용 근사). 익절: 레그별 평단x(1+tp) 고가 터치 시 전량(시가가 높으면 시가), 익절 체결일은 매수/전환 없음.
전환 매도: 비중이 0이 된 쪽은 종가에 전량 매도. 기준(현재 전략)은 w를 1/0으로만 쓰는 같은 시뮬레이션.
간격 g=(EMA빠른-EMA느린)/EMA느린 (롱 종목 분할보정 종가 + 당일 종가). 단계형: g>G 100/0, 0<g<=G 70/30, -G<g<=0 30/70, g<=-G 0/100. 연속형: w=clip(0.5+g/(2G),0,1)."""
import sys; sys.path.insert(0, "..")
from qt.bt.bt_pair import Pair, ema_series, PERIODS
B = 178.0
def gaps(P, fast, slow):
    sp = P.splits.get(P.L, {}); closes = [P.bars[P.L][d][3] for d in P.days]
    fac, adj = 1.0, [0] * len(closes)
    for i in range(len(closes) - 1, -1, -1):
        adj[i] = closes[i] * fac
        if P.days[i] in sp: fac /= sp[P.days[i]]
    ef, es = ema_series(adj, fast), ema_series(adj, slow)
    return {d: (ef[i] - es[i]) / es[i] for i, d in enumerate(P.days)}
def weight(g, mode, G):
    if mode == "base": return 1.0 if g > 0 else 0.0
    if mode == "step": return 1.0 if g > G else 0.7 if g > 0 else 0.3 if g > -G else 0.0
    return min(1.0, max(0.0, 0.5 + g / (2 * G)))
def run(P, gp, a, b, tp, mode, G=0.0):
    ks = (P.L, P.S); pos = {k: [0.0, 0.0] for k in ks}; real = {k: 0.0 for k in ks}
    maxinv = peak = mdd = 0.0; buys = tps = 0; pnl = 0.0
    for d in P.days:
        if not (a <= d <= b): continue
        for k in ks:
            m = P.splits.get(k, {}).get(d)
            if m and pos[k][0]: pos[k][0] *= m; pos[k][1] /= m
        hit = False
        for k in ks:
            sh, av = pos[k]
            if sh > 0:
                o, h, lo, c = P.bars[k][d]; t = av * tp[k]
                if h >= t: real[k] += (max(t, o) - av) * sh; pos[k] = [0.0, 0.0]; tps += 1; hit = True
        if not hit:
            w = weight(gp[d], mode, G)
            for k in ks:
                wk = w if k == P.L else 1 - w; c = P.bars[k][d][3]; sh, av = pos[k]
                if wk <= 1e-9:
                    if sh > 0: real[k] += (c - av) * sh; pos[k] = [0.0, 0.0]
                else:
                    q = B * wk / c; pos[k] = [sh + q, (av * sh + c * q) / (sh + q)]; buys += 1
        maxinv = max(maxinv, sum(p[0] * p[1] for p in pos.values()))
        pnl = sum(real[k] + (P.bars[k][d][3] - pos[k][1]) * pos[k][0] for k in ks); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    return pnl, maxinv, mdd, buys, tps
CASES = {
 "QLD/QID EMA8/12 익절12%": (Pair("QLD", "QID", {"QLD": {"20251120": 2.0}, "QID": {"20261119": 0.25}}), 8, 12, {"QLD": 1.12, "QID": 1.12}),
 "TQQQ/SQQQ EMA3/25 익절10%": (Pair("TQQQ", "SQQQ", {"TQQQ": {"20251120": 2.0}, "SQQQ": {"20251120": 0.2}}), 3, 25, {"TQQQ": 1.10, "SQQQ": 1.10}),
}
for name, (P, f, s, tp) in CASES.items():
    gp = gaps(P, f, s); print(f"##### {name}  (예산 ${B:.0f}/일)")
    for lab, (a, b) in PERIODS.items():
        if lab != "2025~2026": continue
        rows = [("현재 전략(100/0)", "base", 0)] + [(f"단계형 G={g*100:.1f}%", "step", g) for g in (0.005, 0.01, 0.02, 0.04)] + [(f"연속형 G={g*100:.1f}%", "cont", g) for g in (0.01, 0.02, 0.04)]
        for nm, mode, G in rows:
            r = run(P, gp, a, b, tp, mode, G)
            print(f"  {nm:<16} 손익 ${r[0]:>7,.0f} | 최대투입 ${r[1]:>7,.0f} | 수익률 {r[0]/r[1]*100:5.1f}% | MDD ${r[2]:>6,.0f} | 매수 {r[3]:>4} 익절 {r[4]:>3}")
