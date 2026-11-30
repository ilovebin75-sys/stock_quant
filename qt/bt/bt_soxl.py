"""전환 전략 일반 백테스트. 신호 = 롱 종목 EMA(분할 보정 종가), 거래 = 원시 가격 + 분할일 수량/평단 환산.
매수/전환 매도는 종가, 익절은 당일 고가가 평단x(1+tp) 이상이면 그 가격(시가가 더 높으면 시가). 수수료/세금/배당 없음."""
import json

def load(n):
    r = sorted(json.load(open(f"{n}_daily.json"))["result_list"], key=lambda x: x["dt"])
    f = lambda v: float(str(v).replace(",", "").strip().lstrip("+-"))
    return {x["dt"]: (f(x["open_pric"]), f(x["high_pric"]), f(x["low_pric"]), f(x["cur_prc"])) for x in r}

def ema_series(v, n):
    a = 2 / (n + 1); e = v[0]; out = [e]
    for c in v[1:]:
        e = a * c + (1 - a) * e; out.append(e)
    return out

import sys
sys.path.insert(0,'bt')
from bt_pair import *

class P2(Pair):
    def run(self, a, b, fast=10, slow=20, tp=1.10, qty=None, confirm=1):
        sig = self.signal(fast, slow, confirm); ks = (self.L, self.S)
        pos = {k: [0.0, 0.0] for k in ks}; st = {k: dict(real=0.0, buys=0, flips=0, tps=0, maxinv=0.0) for k in ks}
        maxinv = peak = mdd = pnl = 0.0
        series = {}
        for d in self.days:
            if not (a <= d <= b): continue
            for k in ks:
                m = self.splits.get(k, {}).get(d)
                if m and pos[k][0]: pos[k][0] *= m; pos[k][1] /= m
            hit = False
            for k in ks:
                sh, av = pos[k]
                if sh > 0:
                    o, h, lo, c = self.bars[k][d]; tgt = av * tp
                    if h >= tgt:
                        st[k]["real"] += (max(tgt, o) - av) * sh; pos[k] = [0.0, 0.0]; st[k]["tps"] += 1; hit = True
            if not hit:
                for k in ks:
                    c = self.bars[k][d][3]; sh, av = pos[k]
                    if (k == self.L) == sig[d]:
                        q = qty(c) if callable(qty) else qty
                        if q <= 0: st[k]["skip"] = st[k].get("skip", 0) + 1; continue
                        pos[k] = [sh + q, (av * sh + c * q) / (sh + q)]; st[k]["buys"] += 1
                    elif sh > 0:
                        st[k]["real"] += (c - av) * sh; pos[k] = [0.0, 0.0]; st[k]["flips"] += 1
            for k in ks: st[k]["maxinv"] = max(st[k]["maxinv"], pos[k][0] * pos[k][1])
            maxinv = max(maxinv, sum(p[0] * p[1] for p in pos.values()))
            for k in ks: st[k]["pnl"] = st[k]["real"] + (self.bars[k][d][3] - pos[k][1]) * pos[k][0]
            pnl = sum(st[k]["pnl"] for k in ks); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
            series[d] = (pnl, sum(p[0] * p[1] for p in pos.values()))
        return dict(pnl=pnl, maxinv=maxinv, mdd=mdd, st=st, pos=pos, series=series)


if __name__=="__main__":
    P=P2("SOXL","SOXS",{"SOXS":{"20240415":0.1,"20260305":0.05,"20260715":0.1}})
    bud=lambda px:int(200000/1400/px)
    print("데이터",P.days[0],P.days[-1])
    for lab,(a,b) in PERIODS.items():
        print("==",lab)
        for tp in (1.10,1.12,1.15):
            show(f"EMA10/20 익절{round((tp-1)*100)}% (예산20만원)",P.run(a,b,tp=tp,qty=bud))
