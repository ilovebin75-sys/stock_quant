"""QQQM_PRO / PSQ_PRO 근사 백테스트 (키움 일봉이 없을 때). QQQM = QQQ(data/QQQ.csv) x 비율, PSQ = QQQ 일간 수익률의 -1배로 합성.
규칙 (k2 설정과 동일): 신호 = QQQM EMA10/EMA20 (그날 종가를 15:30 현재가로 가정).
  상승: QQQM 종가 매수 floor(400,000원 / (가격 x 1,400)), 보유 PSQ 전량 종가 매도.
  하락: PSQ 종가 매수 floor(QQQM 1주 가격 / PSQ 가격), 보유 QQQM 전량 종가 매도.
  익절: 당일 고가 >= 평단 x tp 이면 그 가격(시가가 더 높으면 시가)에 전량 매도, 그 종목은 그날 매수/전환 없음.
  수수료 0.25%. PSQ 운용보수·괴리, 장중 5분 확인 지연은 반영하지 않음."""
import csv, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEE = 0.0025


def load_qqq():
    rows = []
    with open(ROOT / "data/QQQ.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append((r["Date"].replace("-", ""), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])))
    return sorted(rows)


def qqqm_ratio(qqq):
    m = {}
    with open(ROOT / "qqqm_daily.csv") as f:
        for r in csv.DictReader(f):
            m[r["date"].replace("-", "")] = float(r["close"])
    rs = sorted(m[d] / c for d, o, h, l, c in qqq if d in m)
    return rs[len(rs) // 2]


def build():
    qqq = load_qqq(); k = qqqm_ratio(qqq)
    Q = {d: (o * k, h * k, l * k, c * k) for d, o, h, l, c in qqq}
    P, prev, pc = {}, None, None
    for d, o, h, l, c in qqq:
        if prev is None:
            pc = 30.0; P[d] = (pc, pc, pc, pc)
        else:
            f = lambda x: pc * (1 - (x / prev - 1))
            P[d] = (f(o), f(l), f(h), f(c)); pc = P[d][3]
        prev = c
    last = P[qqq[-1][0]][3]; s = 30.0 / last                                  # 최근 PSQ 가격을 약 $30 로 맞춤 (주수 계산용)
    P = {d: tuple(x * s for x in v) for d, v in P.items()}
    return [d for d, *_ in qqq], Q, P


def ema(vals, n):
    a, e, out = 2 / (n + 1), vals[0], []
    for v in vals:
        e = a * v + (1 - a) * e; out.append(e)
    return out


def run(days, Q, P, start, end, tp=1.10, fast=10, slow=20):
    cl = [Q[d][3] for d in days]; ef, es = ema(cl, fast), ema(cl, slow)
    pos = {"QQQM": [0, 0.0], "PSQ": [0, 0.0]}                                  # 주수, 원가합계
    st = {k: dict(buys=0, flips=0, tps=0, real=0.0) for k in pos}
    peak_cost, rows = 0.0, []
    for i, d in enumerate(days):
        if not (start <= d <= end):
            continue
        bull = ef[i] > es[i]
        tp_today = set()
        for k, B in (("QQQM", Q), ("PSQ", P)):
            sh, cost = pos[k]
            if sh:
                o, h, l, c = B[d]; tgt = cost / sh * tp
                if h >= tgt:
                    px = max(tgt, o); st[k]["real"] += px * sh * (1 - FEE) - cost; pos[k] = [0, 0.0]; st[k]["tps"] += 1; tp_today.add(k)
        for k, B, want in (("QQQM", Q, bull), ("PSQ", P, not bull)):
            if k in tp_today:
                continue
            c = B[d][3]; sh, cost = pos[k]
            if want:
                q = int(450000 // (c * 1400)) if k == "QQQM" else int(Q[d][3] // c)   # QQQM 45만원 안 최대 주수
                if q >= 1:
                    pos[k] = [sh + q, cost + c * q * (1 + FEE)]; st[k]["buys"] += 1
            elif sh:
                st[k]["real"] += c * sh * (1 - FEE) - cost; pos[k] = [0, 0.0]; st[k]["flips"] += 1
        cost_now = sum(p[1] for p in pos.values()); peak_cost = max(peak_cost, cost_now)
        val = Q[d][3] * pos["QQQM"][0] + P[d][3] * pos["PSQ"][0]
        rows.append((d, sum(s["real"] for s in st.values()) + val - cost_now, cost_now, val))
    pnl = rows[-1][1]
    worst = min(((v - c) / c for _, _, c, v in rows if c > 0), default=0.0)
    peak, mdd = 0.0, 0.0
    for _, p, _, _ in rows:
        peak = max(peak, p); mdd = max(mdd, peak - p)
    return dict(pnl=pnl, peak_cost=peak_cost, ret=pnl / peak_cost if peak_cost else 0, worst=worst, mdd=mdd, st=st,
                end=rows[-1][0], start=rows[0][0], pos={k: v[0] for k, v in pos.items()})


if __name__ == "__main__":
    days, Q, P = build()
    periods = {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}
    for lab, (a, b) in periods.items():
        for tp in (1.03, 1.05, 1.07, 1.10, 9.99):
            r = run(days, Q, P, a, b, tp=tp); s = r["st"]
            print(lab, r["start"], r["end"], "tp", tp, "pnl", round(r["pnl"]), "peak", round(r["peak_cost"]), "ret%", round(r["ret"] * 100, 1),
                  "worst%", round(r["worst"] * 100, 1), "mdd", round(r["mdd"]),
                  "Q", s["QQQM"]["buys"], s["QQQM"]["flips"], s["QQQM"]["tps"], round(s["QQQM"]["real"]),
                  "P", s["PSQ"]["buys"], s["PSQ"]["flips"], s["PSQ"]["tps"], round(s["PSQ"]["real"]), r["pos"])
    # 신호 전환 횟수
    cl = [Q[d][3] for d in days]; ef, es = ema(cl, 10), ema(cl, 20)
    for lab, (a, b) in periods.items():
        sw = sum(1 for i in range(1, len(days)) if a <= days[i] <= b and (ef[i] > es[i]) != (ef[i-1] > es[i-1]))
        bd = sum(1 for i in range(len(days)) if a <= days[i] <= b and ef[i] > es[i]); n = sum(1 for d in days if a <= d <= b)
        print(lab, "신호전환", sw, "상승일", bd, "/", n)
