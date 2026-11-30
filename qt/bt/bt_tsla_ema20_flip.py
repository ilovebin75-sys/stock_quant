"""TSLA 롱숏: 현재 규칙(EMA12/30 교차로 전환) vs '종가 < EMA20 이면 롱 전량 매도·TSLS 매수(종가 > EMA20 이면 롱 매수)' 비교.
나머지 규칙(예산 60만원, 익절 1.15, 정지·홀딩, 수수료 0.25%, TSLS 합성 인버스)은 bt_pro_pause_approx.run 과 같다."""
import sys
from qt.bt import bt_pro_pause_approx as B

def run_custom(L, S, start, end, budget, tp, bull_list):
    # bt_pro_pause_approx.run 의 신호만 bull_list 로 바꿔치기
    orig = B.ema
    days = [r[0] for r in L]
    def fake_ema(vals, n):
        return [1.0 if b else 0.0 for b in bull_list] if n == 1 else [0.5] * len(vals)
    B.ema = fake_ema
    try:
        return B.run(L, S, start, end, budget, tp, fast=1, slow=2)
    finally:
        B.ema = orig

L = B.load("TSLA"); S = B.inverse(L)
c = [r[4] for r in L]; days = [r[0] for r in L]
e12, e30, e20 = B.ema(c, 12), B.ema(c, 30), B.ema(c, 20)
sigA = [a > b for a, b in zip(e12, e30)]
sigB = [x > e for x, e in zip(c, e20)]

def flips(sig, s, e):
    out = []
    for i in range(1, len(sig)):
        if s <= days[i] <= e and sig[i - 1] and not sig[i]:
            out.append(i)
    return out

for lab, (s, e) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}.items():
    ra = run_custom(L, S, s, e, 600000, 1.15, sigA); rb = run_custom(L, S, s, e, 600000, 1.15, sigB)
    for name, r in (("EMA12/30", ra), ("종가<EMA20", rb)):
        st = r["st"]
        print(lab, name, "기간", r["start"], r["end"], "최대투입$", round(r["peak"]), "손익$", round(r["pnl"]), "수익률%", round(r["ret"] * 100, 1),
              "최악%", round(r["worst"] * 100, 1), "롱매수", st["L"]["buys"], "롱전환매도", st["L"]["flips"], "롱익절", st["L"]["tps"], "롱실현$", round(st["L"]["real"]),
              "숏매수", st["S"]["buys"], "숏전환매도", st["S"]["flips"], "숏익절", st["S"]["tps"], "숏실현$", round(st["S"]["real"]))
s, e = "20250101", "20261231"
fa, fb = flips(sigA, s, e), flips(sigB, s, e)
print("하락전환 횟수 EMA12/30:", len(fa), " 종가<EMA20:", len(fb))
print("EMA12/30 하락전환일 | 직전(같은 상승구간) 종가<EMA20 첫 이탈일 | 몇 거래일 먼저 | 그 사이 TSLA 등락")
leads = []
for i in fa:
    j = i
    while j > 0 and sigA[j - 1]:
        j -= 1                                   # 이번 상승구간 시작
    cand = [k for k in fb if j <= k <= i]
    if cand:
        k = cand[0]; leads.append(i - k)
        print(days[i], "|", days[k], "|", i - k, "|", f"{(c[i]/c[k]-1)*100:+.1f}%")
    else:
        print(days[i], "| 없음(EMA20 이탈 없이 전환) |", "-")
if leads:
    print("평균", round(sum(leads)/len(leads), 1), "거래일 먼저, 중앙값", sorted(leads)[len(leads)//2])
