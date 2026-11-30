"""롱숏 전환 백테스트 (실제 키움 일봉: 롱 + 실제 인버스). 분할/병합(시가/전일종가 0.6 미만 또는 1.6 초과 갭)은 이전 봉을 보정.
규칙은 bt_pro_pause_approx.run 과 동일 (정지·홀딩, 일목 이탈 포함). 사용: python -m qt.bt.bt_pro_real AMD AMDD 600000,800000 1.05,1.10"""
import sys
from qt.bt.bt_pro_pause_approx import load_kiwoom, run


def adjust(rows):
    out, k = list(rows), []
    for i in range(1, len(out)):
        r = out[i][1] / out[i - 1][4]
        if r < 0.6 or r > 1.6:
            m = round(r) if r > 1 else 1 / round(1 / r)
            k.append((out[i][0], m))
            for j in range(i):
                d, o, h, l, c = out[j]
                out[j] = (d, o * m, h * m, l * m, c * m)
    return out, k


if __name__ == "__main__":
    L, ks = adjust(load_kiwoom(sys.argv[1])); S, ks2 = adjust(load_kiwoom(sys.argv[2]))
    print("splits", ks, ks2, "inverse from", S[0][0])
    budgets = [int(x) for x in sys.argv[3].split(",")]
    tps = [float(x) for x in sys.argv[4].split(",")]
    for lab, (a, b) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "25~26": ("20250101", "20261231")}.items():
        for bud in budgets:
            for tp in tps:
                r = run(L, S, a, b, bud, tp); s = r["st"]
                print(lab, bud, tp, r["start"], "peak", round(r["peak"]), "pnl", round(r["pnl"]), "ret", round(r["ret"] * 100, 1),
                      "worst", round(r["worst"] * 100, 1), "paused", r["paused"], "buys", s["L"]["buys"] + s["S"]["buys"],
                      "flips", s["L"]["flips"] + s["S"]["flips"], "tps", s["L"]["tps"] + s["S"]["tps"], "ichi", s["L"]["ichi"],
                      "bh", round(r["bh"] * 100, 1))
