"""QLD 롱숏전략(EMA 전환, QLD/QID) vs 증권사식 롱숏(QLD 롱 + SSO 숏 동시 보유) 비교. 2025.01~데이터 끝. 읽기 전용.
증권사식 가정: 매일 같은 금액(N)을 롱/숏으로 맞춤(달러중립, 일일 재조정). 일 손익 = N x (QLD 수익률 - SSO 수익률). 숏 비용/대차료/수수료/세금/배당 없음.
 A 고정: 항상 QLD 롱 / SSO 숏.  B 모멘텀: 직전 20일 수익률 높은 쪽 롱, 낮은 쪽 숏(하루 늦게 적용)."""
import json, sys
sys.path.insert(0, "..")
from qt.bt.bt_pair import Pair, load, PERIODS
SPL = {"QLD": {"20251120": 2.0}, "QID": {"20261119": 0.25}}
P = Pair("QLD", "QID", SPL)
def ret(sym, split):
    b = load(sym.lower()); ds = sorted(b); out = {}
    for i in range(1, len(ds)):
        p, c = b[ds[i-1]][3], b[ds[i]][3]
        m = split.get(ds[i])
        if m: p = p / m                       # 분할일 전일 종가를 분할 후 기준으로 환산
        out[ds[i]] = c / p - 1
    return out, ds
rq, dq = ret("QLD", SPL["QLD"]); rs, ds_ = ret("SSO", {"20251120": 2.0})
bad = [(d, round(v, 3)) for d, v in rs.items() if abs(v) > .25]
print("SSO 분할 의심(일간 ±25% 초과):", bad or "없음")
days = [d for d in dq[1:] if d in rs]
def broker(a, b, N, mode):
    pnl = peak = mdd = 0.0; hist = []
    for i, d in enumerate(days):
        if not (a <= d <= b): continue
        if mode == "A": s = 1
        else:
            if i < 21: s = 1
            else:
                q = 1; s_ = 1
                for x in days[i-21:i-1]: q *= 1 + rq[x]; s_ *= 1 + rs[x]
                s = 1 if q >= s_ else -1
        pnl += N * s * (rq[d] - rs[d]); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    return pnl, mdd
print("데이터", days[0], days[-1])
for lab, (a, b) in PERIODS.items():
    r = P.run(a, b, fast=8, slow=12, tp=1.12, qty=1)
    N = r["maxinv"]
    print(f"== {lab}  (증권사식 롱/숏 각 N=${N:,.0f}: 내 전략 최대투입과 같게)")
    print(f"  내 QLD롱숏(EMA8/12, 익절12%, 하루 1주(₩25만 환산)): 손익 ${r['pnl']:,.0f} | 최대투입 ${N:,.0f} | 수익률 {r['pnl']/N*100:.1f}% | MDD ${r['mdd']:,.0f}")
    for m, nm in (("A", "QLD롱/SSO숏 고정"), ("B", "20일 모멘텀 롱숏")):
        p, md = broker(a, b, N, m)
        print(f"  증권사식 {nm}: 손익 ${p:,.0f} | 투입(롱 기준) ${N:,.0f} | 수익률 {p/N*100:.1f}% | MDD ${md:,.0f}")
