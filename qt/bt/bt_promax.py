"""TQQQ/SQQQ 'Pro Max' 연속 비중 백테스트 (연구용, 실제 설정/전략 무관).
g=(EMA10-EMA20)/EMA20, 롱 비중 w=clip(0.5+g/(2G),0,1), 인버스 비중=1-w. G=None이면 기존 이진(w=1/0).
매일 예산 B를 w:(1-w)로 나눠 종가 매수(소수점 수량). trim=True면 비중이 줄어든 쪽은 보유분의 (이전w-오늘w)/이전w 를 종가 매도.
익절: 평단x1.10 고가 도달 시 전량(시가가 더 높으면 시가), 익절한 날은 매수/매도 없음. 수수료/세금/배당 없음."""
import sys; sys.path.insert(0, 'bt')
from bt_pair import *

SPL = {"TQQQ": {"20251120": 2.0}, "SQQQ": {"20251120": 0.2}}
P = Pair("TQQQ", "SQQQ", SPL)
closes = [P.bars["TQQQ"][d][3] for d in P.days]
adj, fac = [0] * len(P.days), 1.0
for i in range(len(P.days) - 1, -1, -1):
    adj[i] = closes[i] * fac
    if P.days[i] in SPL["TQQQ"]: fac /= SPL["TQQQ"][P.days[i]]
ef, es = ema_series(adj, 10), ema_series(adj, 20)
GAP = {d: (ef[i] - es[i]) / es[i] for i, d in enumerate(P.days)}

def run(a, b, G, trim=True, tp=1.10, B=250000 / 1400):
    ks = ("TQQQ", "SQQQ"); pos = {k: [0.0, 0.0] for k in ks}
    st = {k: dict(real=0.0, buys=0.0, tps=0, trims=0) for k in ks}
    prev = None; peak = mdd = pnl = maxinv = 0.0; ser = {}; wsum = n = 0
    for d in P.days:
        if not (a <= d <= b): continue
        for k in ks:
            m = SPL.get(k, {}).get(d)
            if m and pos[k][0]: pos[k][0] *= m; pos[k][1] /= m
        g = GAP[d]
        w = (1.0 if g > 0 else 0.0) if G is None else min(1.0, max(0.0, 0.5 + g / (2 * G)))
        wt = {"TQQQ": w, "SQQQ": 1 - w}
        hit = False
        for k in ks:
            sh, av = pos[k]
            if sh > 0:
                o, h, lo, c = P.bars[k][d]; t = av * tp
                if h >= t: st[k]["real"] += (max(t, o) - av) * sh; pos[k] = [0.0, 0.0]; st[k]["tps"] += 1; hit = True
        if not hit:
            for k in ks:
                c = P.bars[k][d][3]; sh, av = pos[k]
                if trim and prev is not None and sh > 0 and wt[k] < prev[k]:
                    f = (prev[k] - wt[k]) / prev[k]
                    st[k]["real"] += (c - av) * sh * f; pos[k][0] = sh * (1 - f); st[k]["trims"] += 1; sh = pos[k][0]
                q = B * wt[k] / c
                if q > 1e-9:
                    pos[k] = [sh + q, (av * sh + c * q) / (sh + q)]; st[k]["buys"] += 1
        prev = wt
        inv = sum(p[0] * p[1] for p in pos.values()); maxinv = max(maxinv, inv)
        pnl = sum(st[k]["real"] + (P.bars[k][d][3] - pos[k][1]) * pos[k][0] for k in ks)
        peak = max(peak, pnl); mdd = max(mdd, peak - pnl); ser[d] = pnl
        both = min(w, 1 - w); wsum += both; n += 1
    return dict(pnl=pnl, maxinv=maxinv, mdd=mdd, tps=sum(v["tps"] for v in st.values()),
                trims=sum(v["trims"] for v in st.values()), mix=wsum / max(n, 1) * 2, ser=ser)

def line(name, r):
    print(f"  {name:<26} 손익 ${r['pnl']:>7,.0f} | 최대투입 ${r['maxinv']:>7,.0f} | 수익률 {r['pnl']/r['maxinv']*100:5.1f}% | MDD ${r['mdd']:>6,.0f} | 익절 {r['tps']:>3} 감축 {r['trims']:>3} | 혼합도 {r['mix']*100:4.1f}%")

if __name__ == "__main__":
    print("데이터", P.days[0], P.days[-1])
    for lab, (a, b) in PERIODS.items():
        print("==", lab)
        line("기존(이진, 소수수량)", run(a, b, None))
        for G in (0.02, 0.03, 0.05, 0.08, 0.12):
            line(f"ProMax G={G*100:.0f}% 감축O", run(a, b, G, True))
            line(f"ProMax G={G*100:.0f}% 감축X", run(a, b, G, False))
