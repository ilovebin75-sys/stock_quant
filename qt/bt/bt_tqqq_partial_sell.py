"""TQQQ_QLD 규칙 + 'EMA 이탈 분할매도' 조건(P1·P2·P3) 비교 백테스트 (읽기 전용, 주문 없음).

기준 = bin tqqq_qld 현재 규칙: 20회 사이클, A=종가 LOC(주문가=종가x1.10), B=평단-$1 지정가(2회차부터), 익절 평단x1.15 보유 20% 사이클당 1회(5주 이상),
  청산 X: EMA20>EMA60 이고 현재가<EMA20 이면 보유 50%(내림, 최소 1주) 매도, 사이클당 1회, 청산한 날은 A 없음.
추가 매도조건 (모두 EMA20>EMA60 일 때, 시초가가 '전일 기준' EMA 위치로 구간을 정하고, 관찰시점(폐장 30분 전=종가로 근사) 현재가가 해당 EMA 아래로 내려오면):
  P1: 시초가 > EMA5            -> 현재가 < EMA5   이면 보유 10% 매도 (사이클당 1회)
  P2: EMA10 < 시초가 <= EMA5    -> 현재가 < EMA10  이면 보유 20% 매도 (사이클당 1회)
  P3: EMA20 < 시초가 <= EMA10   -> 현재가 < EMA20  이면 보유 20% 매도 (사이클당 1회)
가정: X 가 발동한 날은 P 를 보지 않는다. P 로 판 날에도 A/B 는 평소대로(옵션 --skipA 면 A 없음). 매도 체결가 = 종가 x --sellmult(기본 1.0).
수수료 0.25%, 환율 1400, 예산 50만원. 수익률 = 손익 / 최대 보유원가(기간 중 평단x보유수량의 최댓값). 지표(EMA)는 데이터 처음부터, 매매는 시작일부터.
사용: python bt_tqqq_partial_sell.py --data tqqq_daily.json [--extra 오래된데이터.json] [--start 2023-01-02]"""
import argparse, json
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path
import sys

sys.path.insert(0, str(Path.home()))
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits

FEE, FX = 0.0025, 1400.0


def ema_list(v, n):
    a, out, e = 2 / (n + 1), [], v[0]
    for i, x in enumerate(v):
        e = x if i == 0 else a * x + (1 - a) * e
        out.append(e)
    return out


def run(bars, start, end, budget=500000, x_mode="half", p_rules=(), sellmult=1.0, skipA=False, tp=1.15, cyc=20, qty=None):
    """x_mode: 'none' | 'half'(현재 규칙, 사이클당 1회 50%) | 'full'(예전 규칙: 조건 맞을 때마다 전량)."""
    c_all = [float(b["c"]) for b in bars]
    e = {n: ema_list(c_all, n) for n in (5, 10, 20, 60)}
    sh, cost = 0, 0.0
    net = peak = real = 0.0
    day1 = None
    n_sess = 0
    used = {}                                   # (규칙, 사이클번호) -> True
    cnt = dict(A=0, B=0, S=0, X=0, P1=0, P2=0, P3=0)
    rows = []
    for i, b in enumerate(bars):
        d = b["d"]
        if d < start or d > end:
            continue
        o, h, l, c = (float(b[k]) for k in "ohlc")
        cyc_no = None if day1 is None else n_sess // cyc
        cday = None if day1 is None else n_sess % cyc + 1
        s_fill = False

        def sell(q, px):
            nonlocal sh, cost, real, net
            avg = cost / sh
            real += px * q * (1 - FEE) - avg * q
            net -= px * q * (1 - FEE)
            cost -= avg * q
            sh -= q
            if sh == 0:
                cost = 0.0

        # 익절 S (사이클당 1회)
        if tp and sh >= 5 and cyc_no is not None and not used.get(("S", cyc_no)):
            tgt = round(cost / sh * tp, 2)
            q = int(sh * 0.2)
            if q >= 1 and h >= tgt:
                sell(q, max(tgt, o))
                used[("S", cyc_no)] = True
                s_fill = True
                cnt["S"] += 1
        # B (2회차부터)
        if not s_fill and cday is not None and cday >= 2 and sh >= 1:
            bp = round(cost / sh - 1.0, 2)
            q = (qty if bp > 0 else 0) if qty else (int(budget // (bp * FX)) if bp > 0 else 0)      # qty: A/B 고정 수량(주)
            if q >= 1 and l <= bp:
                px = min(bp, o)
                amt = px * q * (1 + FEE)
                sh += q
                cost += amt
                net += amt
                cnt["B"] += 1
        up = e[20][i] > e[60][i]
        exited = False
        sold_p = False
        # 청산 X
        if x_mode != "none" and sh >= 1 and up and c < e[20][i]:
            if x_mode == "full":
                sell(sh, c * sellmult)
                cnt["X"] += 1
                exited = True
            elif cyc_no is not None and not used.get(("X", cyc_no)):
                q = max(1, int(sh * 0.5))
                sell(q, c * sellmult)
                used[("X", cyc_no)] = True
                cnt["X"] += 1
                exited = True
        # 추가 매도 P1~P3 (X 가 발동한 날은 제외)
        if not exited and sh >= 1 and up and i > 0 and cyc_no is not None:
            e5p, e10p, e20p = e[5][i - 1], e[10][i - 1], e[20][i - 1]
            if o > e5p:
                tier, lim, frac = "P1", e[5][i], 0.10
            elif e10p < o <= e5p:
                tier, lim, frac = "P2", e[10][i], 0.20
            elif e20p < o <= e10p:
                tier, lim, frac = "P3", e[20][i], 0.20
            else:
                tier = None
            if tier and tier in p_rules and c < lim and not used.get((tier, cyc_no)):
                q = int(sh * frac)
                if q >= 1:
                    sell(q, c * sellmult)
                    used[(tier, cyc_no)] = True
                    cnt[tier] += 1
                    sold_p = True
        # A (종가 LOC)
        if not s_fill and not exited and not (skipA and sold_p):
            q = qty if qty else int(budget // (round(c * 1.10, 2) * FX))
            if q >= 1:
                amt = c * q * (1 + FEE)
                sh += q
                cost += amt
                net += amt
                cnt["A"] += 1
                if day1 is None:
                    day1 = d
        if day1 is not None:
            n_sess += 1
        peak = max(peak, net)
        rows.append((d, real + sh * c - cost, cost, sh * c, net))
    pnl = rows[-1][1]
    pk, mdd = float("-inf"), 0.0
    for _, p_, _, _, _ in rows:
        pk = max(pk, p_)
        mdd = max(mdd, pk - p_)
    worst = min(((v - k) / k for _, _, k, v, _ in rows if k > 0), default=0.0)
    inv = [r[2] for r in rows if r[2] > 0]
    first = next(b for b in bars if b["d"] >= start)
    last = [b for b in bars if b["d"] <= end][-1]
    peak_cost = max((r[2] for r in rows), default=0.0)               # 최대 보유원가(평단x보유수량). 수익률 분모
    return dict(pnl=pnl, peak=peak_cost, ret=pnl / peak_cost if peak_cost else 0.0, mdd=mdd, worst=worst, cnt=cnt, sh=sh,
                avg_inv=sum(inv) / len(inv) if inv else 0.0, ret_avg=pnl / (sum(inv) / len(inv)) if inv else 0.0,
                bh=float(last["c"]) / float(first["c"]) - 1, end=rows[-1][0])


VARIANTS = [
    ("기준(현재: 청산 50%)", dict(x_mode="half", p_rules=())),
    ("기준+P1", dict(x_mode="half", p_rules=("P1",))),
    ("기준+P2", dict(x_mode="half", p_rules=("P2",))),
    ("기준+P3", dict(x_mode="half", p_rules=("P3",))),
    ("기준+P1+P2", dict(x_mode="half", p_rules=("P1", "P2"))),
    ("기준+P1+P2+P3", dict(x_mode="half", p_rules=("P1", "P2", "P3"))),
    ("청산없음", dict(x_mode="none", p_rules=())),
    ("청산없음+P1", dict(x_mode="none", p_rules=("P1",))),
    ("청산없음+P2", dict(x_mode="none", p_rules=("P2",))),
    ("청산없음+P3", dict(x_mode="none", p_rules=("P3",))),
    ("청산없음+P1+P2+P3", dict(x_mode="none", p_rules=("P1", "P2", "P3"))),
    ("(참고) 예전 청산: 전량·매번", dict(x_mode="full", p_rules=())),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path.home() / "qt/tqqq_daily.json"))
    ap.add_argument("--extra", default=None, help="더 오래된 일봉 파일(같은 형식), 앞에 이어 붙임")
    ap.add_argument("--start", default="2023-01-02")
    ap.add_argument("--end", default="2026-12-31")
    ap.add_argument("--sellmult", type=float, default=1.0)
    ap.add_argument("--skipA", action="store_true")
    ap.add_argument("--notp", action="store_true", help="익절(S) 없음")
    ap.add_argument("--budget", type=float, default=500000)
    ap.add_argument("--qty", type=int, default=None, help="A/B 고정 수량(주). 주면 --budget 무시")
    ap.add_argument("--tp", type=float, default=1.15, help="익절 배수")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    bars = load_bars(a.data)
    if a.extra:
        old = load_bars(a.extra)
        seen = {b["d"] for b in bars}
        bars = sorted([b for b in old if b["d"] not in seen] + bars, key=lambda b: b["d"])
    bars, splits = adjust_splits(bars)
    s0, e0 = date.fromisoformat(a.start), date.fromisoformat(a.end)
    print("데이터", bars[0]["d"], "~", bars[-1]["d"], len(bars), "일 / 분할", splits, "/ 매도체결가 종가x", a.sellmult, "/ skipA", a.skipA, "/ 익절", "없음" if a.notp else "1.15")
    years = sorted({b["d"].year for b in bars if s0 <= b["d"] <= e0})
    periods = [(str(y), max(s0, date(y, 1, 1)), min(e0, date(y, 12, 31))) for y in years] + [("전체", s0, e0)]
    out = {}
    for lab, s, e in periods:
        print(f"\n===== {lab} ({s} ~ {e}) =====")
        print(f"{'전략':<26}{'손익$':>9}{'최대원가$':>10}{'수익률%':>9}{'최대낙폭$':>10}{'최악평가%':>10}{'끝보유':>6}  건수")
        for name, kw in VARIANTS:
            r = run(bars, s, e, a.budget, sellmult=a.sellmult, skipA=a.skipA, tp=(None if a.notp else a.tp), qty=a.qty, **kw)
            out[(lab, name)] = r
            c = r["cnt"]
            print(f"{name:<26}{r['pnl']:>9.0f}{r['peak']:>10.0f}{r['ret']*100:>9.1f}{r['mdd']:>10.0f}{r['worst']*100:>10.1f}{r['sh']:>6}  "
                  f"A{c['A']} B{c['B']} S{c['S']} X{c['X']} P1:{c['P1']} P2:{c['P2']} P3:{c['P3']}")
        r0 = next(iter(out.values()))
        print(f"(참고) 그냥 보유 {r0['bh']*100:.1f}%" if False else "")
    if a.json:
        Path(a.json).write_text(json.dumps({f"{k[0]}|{k[1]}": {**v, "end": str(v["end"])} for k, v in out.items()}, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
