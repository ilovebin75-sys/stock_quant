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

class Pair:
    def __init__(self, long_sym, short_sym, splits):
        """splits: {sym: {date: 보유수량 배수}} (2:1 분할 = 2.0, 1:4 병합 = 0.25)"""
        self.L, self.S, self.splits = long_sym, short_sym, splits
        self.bars = {long_sym: load(long_sym.lower()), short_sym: load(short_sym.lower())}
        self.days = sorted(set(self.bars[long_sym]) & set(self.bars[short_sym]))

    def signal(self, fast, slow, confirm=1):
        adj, f = [], 1.0
        closes = [self.bars[self.L][d][3] for d in self.days]
        mult = [1.0] * len(self.days)                      # 롱 종목 분할 보정 (미래 분할 배수의 역수를 과거에 곱함)
        sp = self.splits.get(self.L, {})
        fac = 1.0
        for i in range(len(self.days) - 1, -1, -1):
            if self.days[i] in sp: fac /= sp[self.days[i]]
            mult[i] = fac if True else 1.0
        # 분할일 당일 봉은 분할 후 가격이므로 그 전 봉부터 보정
        fac, adj = 1.0, [0] * len(self.days)
        for i in range(len(self.days) - 1, -1, -1):
            adj[i] = closes[i] * fac
            if self.days[i] in sp: fac /= sp[self.days[i]]
        ef, es = ema_series(adj, fast), ema_series(adj, slow)
        raw = [ef[i] > es[i] for i in range(len(adj))]
        out, cur, run = {}, raw[0], 0
        for i, r in enumerate(raw):
            if r != cur:
                run += 1
                if run >= confirm: cur, run = r, 0
            else: run = 0
            out[self.days[i]] = cur
        return out

    def run(self, a, b, fast=10, slow=20, tp=1.10, qty=2, confirm=1):
        sig = self.signal(fast, slow, confirm); ks = (self.L, self.S)
        pos = {k: [0.0, 0.0] for k in ks}; st = {k: dict(real=0.0, buys=0, flips=0, tps=0, maxinv=0.0) for k in ks}
        maxinv = peak = mdd = pnl = 0.0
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
                        pos[k] = [sh + qty, (av * sh + c * qty) / (sh + qty)]; st[k]["buys"] += 1
                    elif sh > 0:
                        st[k]["real"] += (c - av) * sh; pos[k] = [0.0, 0.0]; st[k]["flips"] += 1
            for k in ks: st[k]["maxinv"] = max(st[k]["maxinv"], pos[k][0] * pos[k][1])
            maxinv = max(maxinv, sum(p[0] * p[1] for p in pos.values()))
            for k in ks: st[k]["pnl"] = st[k]["real"] + (self.bars[k][d][3] - pos[k][1]) * pos[k][0]
            pnl = sum(st[k]["pnl"] for k in ks); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
        return dict(pnl=pnl, maxinv=maxinv, mdd=mdd, st=st, pos=pos)

def show(name, r):
    s = r["st"]; t = lambda key: sum(v[key] for v in s.values())
    print(f"  {name}: 손익 ${r['pnl']:,.0f} | 최대투입 ${r['maxinv']:,.0f} | 수익률 {r['pnl']/r['maxinv']*100:.1f}% | MDD ${r['mdd']:,.0f} | "
          f"매수 {t('buys')} 전환매도 {t('flips')} 익절 {t('tps')}")
    for k, v in s.items():
        print(f"      {k}: 손익 ${v['pnl']:,.0f} | 최대투입 ${v['maxinv']:,.0f} | 매수 {v['buys']} 전환매도 {v['flips']} 익절 {v['tps']}")

PERIODS = {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}
if __name__ == "__main__":
    import sys
    which = sys.argv[1]
    if which == "qld":
        P = Pair("QLD", "QID", {"QLD": {"20251120": 2.0}, "QID": {"20261119": 0.25}}); tp = 1.10
    else:
        P = Pair("TQQQ", "SQQQ", {"TQQQ": {"20251120": 2.0}, "SQQQ": {"20251120": 0.2}}); tp = 1.12
    print("데이터", P.days[0], P.days[-1])
    for lab, (a, b) in PERIODS.items():
        print("==", lab)
        show(f"기본 EMA10/20 익절{round((tp-1)*100)}%", P.run(a, b, tp=tp))
        show("참고 EMA5/10", P.run(a, b, fast=5, slow=10, tp=tp))
