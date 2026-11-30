"""SPCX/DSPC 롱숏 백테스트 (bt_pro_pause_approx.run 과 같은 규칙). 이력이 짧아 두 구간:
 A) 합성 인버스(SPCX -1배) 2026-07-13~ (EMA20 준비 20봉 이후)  B) 실제 DSPC 2026-08-27~"""
import sys
from qt.bt.bt_pro_pause_approx import load_kiwoom, inverse, run
from qt.bt.bt_pro_real import adjust
L, _ = adjust(load_kiwoom("SPCX")); S, _ = adjust(load_kiwoom("DSPC")); SY = inverse(L, last_price=S[-1][4])
budgets = [int(x) for x in sys.argv[1].split(",")]; tps = [float(x) for x in sys.argv[2].split(",")]
for lab, inv, a in (("A합성", SY, "20260713"), ("B실제", S, "20260827")):
    for bud in budgets:
        for tp in tps:
            r = run(L, inv, a, "20261231", bud, tp); s = r["st"]
            print(lab, bud, tp, r["start"], r["end"], "peak", round(r["peak"]), "pnl", round(r["pnl"]), "ret", round(r["ret"] * 100, 1),
                  "worst", round(r["worst"] * 100, 1), "paused", r["paused"], "buys", s["L"]["buys"], s["S"]["buys"],
                  "flips", s["L"]["flips"] + s["S"]["flips"], "tps", s["L"]["tps"], s["S"]["tps"], "ichi", s["L"]["ichi"],
                  "pos", r["pos"], "bh", round(r["bh"] * 100, 1))
