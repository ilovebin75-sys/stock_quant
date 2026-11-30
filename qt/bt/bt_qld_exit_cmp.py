"""k2 QLD 규칙(20회 사이클, A=종가 LOC 25만원, B=평단-$1 25만원, 익절 평단x1.15 보유 20% 사이클당 1회, 첫 진입 조건 없음)
청산 규칙(X) 있음/없음 비교. X: 장 마감 25분 전 현재가(=그날 종가로 근사)로 EMA20>EMA60 이고 가격<EMA20 이면
미체결(A) 취소 + 보유 전량 매도(종가 x 0.97 로 보수적 근사, --xfill close 면 종가). 수수료 0.25%, 환율 1400.
사용: python -m qt.bt.bt_qld_exit_cmp [symbol] [budget_krw]"""
import sys
from decimal import Decimal as D
from pathlib import Path
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits

FEE, FX = 0.0025, 1400.0

def ema_list(v, n):
    a, out = 2 / (n + 1), []
    e = v[0]
    for i, x in enumerate(v):
        e = x if i == 0 else a * x + (1 - a) * e
        out.append(e)
    return out

def run(bars, start, end, budget, exit_on, xmult=0.97, tp=1.15, cyc=20, stop=None):
    """stop=0.10 이면 하락추세(EMA20<=EMA60)에서 가격 <= 평단 x (1-stop) 일 때 전량 손절(마감 25분 전, 종가 근사)."""
    c_all = [float(b["c"]) for b in bars]
    e20, e60 = ema_list(c_all, 20), ema_list(c_all, 60)
    sh, cost = 0, 0.0
    net, peak, real = 0.0, 0.0, 0.0
    day1 = None; n_sess = 0; tp_cycle = -1
    cnt = dict(A=0, B=0, S=0, X=0, L=0)
    rows = []
    for i, b in enumerate(bars):
        d = b["d"]
        if d < start or d > end:
            continue
        o, h, l, c = (float(b[k]) for k in "ohlc")
        cyc_no = None if day1 is None else n_sess // cyc
        cday = None if day1 is None else n_sess % cyc + 1
        s_fill = False
        # 익절 S (장 시작부터 지정가)
        if sh >= 5 and cyc_no is not None and tp_cycle != cyc_no:
            tgt = round(cost / sh * tp, 2); q = int(sh * 0.2)
            if h >= tgt:
                px = max(tgt, o); avg = cost / sh
                real += px * q * (1 - FEE) - avg * q; net -= px * q * (1 - FEE)
                cost -= avg * q; sh -= q; tp_cycle = cyc_no; s_fill = True; cnt["S"] += 1
        # B (2회차부터)
        if not s_fill and cday is not None and cday >= 2 and sh >= 1:
            bp = round(cost / sh - 1.0, 2); q = int(budget // (bp * FX))
            if q >= 1 and l <= bp:
                px = min(bp, o); amt = px * q * (1 + FEE)
                sh += q; cost += amt; net += amt; cnt["B"] += 1
        # 청산 X (마감 25분 전, 종가로 근사)
        exited = False
        if exit_on and sh >= 1 and e20[i] > e60[i] and c < e20[i]:
            px = c * xmult; avg = cost / sh
            real += px * sh * (1 - FEE) - cost; net -= px * sh * (1 - FEE)
            sh, cost = 0, 0.0; exited = True; cnt["X"] += 1
        if stop is not None and not exited and sh >= 1 and e20[i] <= e60[i] and c <= cost / sh * (1 - stop):
            px = c * xmult
            real += px * sh * (1 - FEE) - cost; net -= px * sh * (1 - FEE)
            sh, cost = 0, 0.0; exited = True; cnt["L"] += 1
        # A (종가 LOC)
        if not s_fill and not exited:
            q = int(budget // (round(c * 1.10, 2) * FX))
            if q >= 1:
                amt = c * q * (1 + FEE); sh += q; cost += amt; net += amt; cnt["A"] += 1
                if day1 is None:
                    day1 = d
        if day1 is not None:
            n_sess += 1
        peak = max(peak, net)
        val = sh * c
        rows.append((d, real + val - cost, cost, val))
    pnl = rows[-1][1]
    pk, mdd = float("-inf"), 0.0
    for _, p_, _, _ in rows:
        pk = max(pk, p_); mdd = max(mdd, pk - p_)
    worst = min(((v - k) / k for _, _, k, v in rows if k > 0), default=0.0)
    first = next(b for b in bars if b["d"] >= start); last = [b for b in bars if b["d"] <= end][-1]
    return dict(pnl=pnl, mdd=mdd, peak=peak, ret=pnl / peak if peak else 0.0, real=real, worst=worst, cnt=cnt, sh=sh,
                end=rows[-1][0], bh=float(last["c"]) / float(first["c"]) - 1)

if __name__ == "__main__":
    from datetime import date
    sym = sys.argv[1] if len(sys.argv) > 1 else "qld"
    budget = float(sys.argv[2]) if len(sys.argv) > 2 else 250000
    bars, splits = adjust_splits(load_bars(Path(__file__).resolve().parents[1] / f"{sym}_daily.json"))
    print("splits", splits, "data", bars[0]["d"], "~", bars[-1]["d"])
    for lab, s, e in (("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026", date(2026, 1, 1), date(2026, 12, 31)),
                      ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))):
        for name, on in (("청산없음", False), ("청산있음", True)):
            r = run(bars, s, e, budget, on)
            print(lab, name, "끝", r["end"], "최대투입$", round(r["peak"]), "손익$", round(r["pnl"]), "수익률%", round(r["ret"] * 100, 1),
                  "실현$", round(r["real"]), "최악%", round(r["worst"] * 100, 1), "건수", r["cnt"], "끝보유", r["sh"], "그냥보유%", round(r["bh"] * 100, 1))
