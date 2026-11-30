"""tqqq_pro / sqqq_pro 일봉 백테스트. 원시(미수정) 가격 + 분할일에 수량/평단 환산. 수수료/세금/배당 없음.
신호: TQQQ EMA(f)/EMA(s) (종가를 15:30 현재가로 가정). 매수/전환매도는 종가 체결, 익절은 당일 고가가 평단x1.12 이상이면 그 가격(시가가 더 높으면 시가)."""
import json, sys
from datetime import date

def load(n):
    r = sorted(json.load(open(f"qt/{n}_daily.json" if False else f"{n}_daily.json"))["result_list"], key=lambda x: x["dt"])
    f = lambda v: float(str(v).replace(",", "").strip().lstrip("+-"))
    return [(x["dt"], f(x["open_pric"]), f(x["high_pric"]), f(x["low_pric"]), f(x["cur_prc"])) for x in r]

T, S = load("tqqq"), load("sqqq")
tm = {b[0]: b for b in T}; sm = {b[0]: b for b in S}
days = [d for d in sorted(tm) if d in sm]
SPLIT = {"TQQQ": {"20251120": 2.0}, "SQQQ": {"20251120": 0.2}}   # 보유수량 배수 (TQQQ 2:1, SQQQ 1:5 병합)

def ema_series(closes, n):
    a = 2 / (n + 1); e = closes[0]; out = [e]
    for c in closes[1:]:
        e = a * c + (1 - a) * e; out.append(e)
    return out

def run(start, end, sides=("TQQQ", "SQQQ"), qty=2, fast=5, slow=10, tp=1.12, tp_on=True):
    cl = [tm[d][4] for d in days]
    ef, es = ema_series(cl, fast), ema_series(cl, slow)
    sig = {d: ef[i] > es[i] for i, d in enumerate(days)}
    pos = {k: [0.0, 0.0] for k in ("TQQQ", "SQQQ")}          # shares, avg
    bars = {"TQQQ": tm, "SQQQ": sm}
    realized = 0.0; buys = sells_flip = tps = 0; maxinv = 0.0; peak = 0.0; mdd = 0.0; trades = []
    for d in days:
        if not (start <= d <= end):
            continue
        for k in pos:                                          # 분할 환산
            m = SPLIT[k].get(d)
            if m and pos[k][0]:
                pos[k][0] *= m; pos[k][1] /= m
        tp_today = set()
        if tp_on:
            for k in sides:
                sh, av = pos[k]
                if sh > 0:
                    _, o, h, lo, c = bars[k][d]; tgt = av * tp
                    if h >= tgt:
                        px = max(tgt, o) if o >= tgt else tgt
                        realized += (px - av) * sh; pos[k] = [0.0, 0.0]; tps += 1; tp_today.add(k)
                        trades.append((d, k, "TP", round(px, 2)))
        if not tp_today:
            bull = sig[d]
            for k in sides:
                c = bars[k][d][4]
                buy_side = (k == "TQQQ") == bull
                sh, av = pos[k]
                if buy_side:
                    pos[k] = [sh + qty, (av * sh + c * qty) / (sh + qty)]; buys += 1
                elif sh > 0:
                    realized += (c - av) * sh; pos[k] = [0.0, 0.0]; sells_flip += 1
                    trades.append((d, k, "FLIP", round(c, 2)))
        else:
            pass
        inv = sum(p[0] * p[1] for p in pos.values()); maxinv = max(maxinv, inv)
        unreal = sum((bars[k][d][4] - p[1]) * p[0] for k, p in pos.items() if p[0])
        pnl = realized + unreal; peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    pnl = realized + unreal
    return dict(pnl=pnl, maxinv=maxinv, ret=pnl / maxinv * 100 if maxinv else 0, mdd=mdd, buys=buys, flips=sells_flip, tps=tps,
                open=dict(pos), trades=trades)

def show(title, r):
    print(f"{title}: 손익 ${r['pnl']:,.0f} | 최대투입 ${r['maxinv']:,.0f} | 수익률 {r['ret']:.1f}% | MDD ${r['mdd']:,.0f} | "
          f"매수 {r['buys']} 전환매도 {r['flips']} 익절 {r['tps']}")

if __name__ == "__main__":
    print("데이터", days[0], days[-1], len(days))
    for label, (a, b) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}.items():
        print("==", label)
        show("TQQQ+SQQQ 전환(익절 12%)", run(a, b))
        show("TQQQ+SQQQ 전환(익절 없음)", run(a, b, tp_on=False))
        show("TQQQ만(상승 신호만 매수)", run(a, b, sides=("TQQQ",)))
        show("SQQQ만(하락 신호만 매수)", run(a, b, sides=("SQQQ",)))
