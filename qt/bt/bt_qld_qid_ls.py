"""증권사식 롱숏을 QLD 롱 + QID 숏(같은 금액, 일일 재조정)으로 계산. 참고용. 읽기 전용."""
import sys; sys.path.insert(0, "..")
from qt.bt.bt_pair import load, PERIODS
def ret(sym, split):
    b = load(sym.lower()); ds = sorted(b); out = {}
    for i in range(1, len(ds)):
        p, c = b[ds[i-1]][3], b[ds[i]][3]; m = split.get(ds[i])
        if m: p = p / m
        out[ds[i]] = c / p - 1
    return out
rq, ri = ret("QLD", {"20251120": 2.0}), ret("QID", {"20261119": 0.25})
print("QID 이상치:", [(d, round(v, 2)) for d, v in ri.items() if abs(v) > .25] or "없음")
N = 5993
for lab, (a, b) in PERIODS.items():
    pnl = peak = mdd = 0.0
    for d in sorted(rq):
        if d in ri and a <= d <= b:
            pnl += N * (rq[d] - ri[d]); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    print(f"{lab}: QLD롱/QID숏 손익 ${pnl:,.0f} | 수익률 {pnl/N*100:.1f}% | MDD ${mdd:,.0f}")
print("-- QLD 롱 + QID 롱 (각 N, 일일 재조정; 방향 상쇄)")
for lab, (a, b) in PERIODS.items():
    pnl = peak = mdd = 0.0
    for d in sorted(rq):
        if d in ri and a <= d <= b:
            pnl += N * (rq[d] + ri[d]); peak = max(peak, pnl); mdd = max(mdd, peak - pnl)
    print(f"{lab}: QLD롱+QID롱 손익 ${pnl:,.0f} | 수익률(한쪽 N 기준) {pnl/N*100:.1f}% | 총투입 ${2*N:,} 기준 {pnl/(2*N)*100:.1f}% | MDD ${mdd:,.0f}")
