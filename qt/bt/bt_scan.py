"""여러 롱숏 후보 예산 x 익절 스캔. 사용: python -m qt.bt.bt_scan LONG SHORT START budgets tps [synthetic]"""
import sys
from qt.bt.bt_pro_pause_approx import load_kiwoom, inverse, run
from qt.bt.bt_pro_real import adjust
L, k = adjust(load_kiwoom(sys.argv[1])); S, k2 = adjust(load_kiwoom(sys.argv[2]))
if len(sys.argv) > 6:
    S = inverse(L, last_price=S[-1][4])
start = sys.argv[3]
lp = [r for r in L if r[0] >= start]
print("splits", k, k2, "price", round(lp[0][4], 2), "->", round(L[-1][4], 2), "min", round(min(r[3] for r in lp), 2), "max", round(max(r[2] for r in lp), 2))
for bud in [int(x) for x in sys.argv[4].split(",")]:
    for tp in [float(x) for x in sys.argv[5].split(",")]:
        r = run(L, S, start, "20261231", bud, tp); s = r["st"]
        print(bud // 10000, "없음" if tp > 9 else tp, r["start"], "peak", round(r["peak"]), "ret", round(r["ret"] * 100, 1), "pnl", round(r["pnl"]),
              "buys", s["L"]["buys"] + s["S"]["buys"], "tps", s["L"]["tps"] + s["S"]["tps"], "worst", round(r["worst"] * 100, 1),
              "paused", r["paused"], "ichi", s["L"]["ichi"], "bh", round(r["bh"] * 100, 1))
