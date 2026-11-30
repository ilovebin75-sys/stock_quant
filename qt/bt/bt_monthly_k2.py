"""켜진 k2 롱숏 6쌍의 월별 손익 (2025-01~). 손익 = 실현 + 월말 평가 변화. 출력: qt/bt/monthly_k2.csv"""
import csv
from qt.bt.bt_pro_pause_approx import load, load_kiwoom, inverse, run, ROOT
from qt.bt.bt_pro_real import adjust
from qt.bt.bt_qqqm_psq_approx import qqqm_ratio


def qqqm():
    q = load("QQQ"); k = qqqm_ratio(q); L = [(d, o * k, h * k, l * k, c * k) for d, o, h, l, c in q]
    return L, inverse(L)


def real(a, b):
    return adjust(load_kiwoom(a))[0], adjust(load_kiwoom(b))[0]


def orcl_hybrid():
    """ORCS 설정일(2025-11-19) 전은 ORCL -1배 합성, 이후 실제 ORCS."""
    L, S = real("ORCL", "ORCS")
    syn = inverse([r for r in L if r[0] <= S[0][0]], last_price=S[0][4])
    return L, [r for r in syn if r[0] < S[0][0]] + S


PAIRS = [("QQQM", qqqm, 450000, 1.07, "20250101"),
         ("TSLA", lambda: (lambda L: (L, inverse(L)))(load("TSLA")), 600000, 1.15, "20250101"),
         ("META", lambda: real("META", "METD"), 1000000, 1.07, "20250101"),
         ("NFLX", lambda: real("NFLX", "NFXS"), 200000, 1.10, "20250101"),
         ("AMD", lambda: real("AMD", "AMDD"), 1000000, 1.05, "20250101"),
         ("SPCX", lambda: real("SPCX", "DSPC"), 400000, 1.15, "20250101"),
         ("ORCL", lambda: orcl_hybrid(), 400000, 1.05, "20250101"),
         ("AVGO", lambda: real("AVGO", "AVS"), 800000, 1.05, "20250101"),
         ("PLTR", lambda: real("PLTR", "PLTD"), 500000, 1.15, "20250101")]

EMA = {"TSLA": (12, 30), "AVGO": (12, 30), "PLTR": (12, 30), "MU": (12, 30)}   # 2026-11-23 변경, 나머지 10/20

if __name__ == "__main__":
    out = {}
    for name, f, bud, tp, a in PAIRS:
        L, S = f(); r = run(L, S, a, "20261231", bud, tp, *EMA.get(name, (10, 20)))
        print(name, r["start"], r["end"], "pnl", round(r["pnl"]), "peak", round(r["peak"]), "ret", round(r["ret"] * 100, 1))
        last = {}
        for d, cum, *_ in r["rows"]:
            last[d[:6]] = cum
        prev = 0.0
        for m in sorted(last):
            out.setdefault(m, {})[name] = last[m] - prev; prev = last[m]
    names = [p[0] for p in PAIRS]
    with open(ROOT / "qt/bt/monthly_k2.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["month"] + names)
        for m in sorted(out):
            w.writerow([f"{m[:4]}-{m[4:]}"] + [round(out[m].get(n, 0.0), 1) for n in names])
