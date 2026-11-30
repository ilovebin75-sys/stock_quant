"""롱숏 전환 + 정지·홀딩(일목 이탈) 근사 백테스트 (qqqm_pro/psq_pro, tsla_pro/tsls_pro 와 같은 규칙).
롱 = data/<SYM>.csv 일봉, 숏 = 롱 일간 수익률의 -1배로 합성(PSQ/TSLS 1배 인버스 근사, 운용보수·괴리 미반영).
  신호: 롱 EMA10/EMA20 (그날 종가를 15:30 현재가로 가정).
  평상시: 상승 -> 롱 종가 매수 floor(budget/(가격x1400)), 숏 전량 매도 / 하락 -> 숏 매수 floor(롱 1주 가격/숏 가격), 롱 전량 매도.
          익절: 고가 >= 평단 x tp -> 그 가격(시가가 더 높으면 시가) 전량 매도, 그 종목 당일 매수/전환 없음.
  정지: 롱 1주 > budget (시가 기준이면 장중 익절도 정지, 종가 기준이면 15:30 매수/전환 정지). 롱 보유분 홀딩, 숏도 정지.
        정지 중 종가 < 전환선(최근 8봉 + 오늘 종가) 또는 < 구름 하단(26봉 전 선행스팬) -> 롱 전량 매도.
  수수료 0.25%."""
import csv, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEE, FX = 0.0025, 1400


def load_kiwoom(sym):
    """키움 일봉 qt/<sym>_daily.json (dl_daily.py 로 받은 원시 일봉)."""
    import json
    raw = json.load(open(ROOT / f"qt/{sym.lower()}_daily.json"))["result_list"]
    f = lambda v: float(str(v).replace(",", "").strip().lstrip("+-"))
    return sorted((str(r["dt"]).strip(), f(r["open_pric"]), f(r["high_pric"]), f(r["low_pric"]), f(r["cur_prc"])) for r in raw)


def load(sym, scale=1.0):
    rows = []
    if not (ROOT / f"data/{sym}.csv").exists() and (ROOT / f"qt/{sym.lower()}_daily.json").exists():
        return [(d, o * scale, h * scale, l * scale, c * scale) for d, o, h, l, c in load_kiwoom(sym)]
    with open(ROOT / f"data/{sym}.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append((r["Date"].replace("-", ""), *(float(r[k]) * scale for k in ("Open", "High", "Low", "Close"))))
    return sorted(rows)


def inverse(long_rows, last_price=30.0):
    out, prev, pc = [], None, 1.0
    for d, o, h, l, c in long_rows:
        if prev is None:
            out.append((d, pc, pc, pc, pc))
        else:
            f = lambda x: pc * (1 - (x / prev - 1))
            out.append((d, f(o), f(l), f(h), f(c))); pc = out[-1][4]
        prev = c
    s = last_price / out[-1][4]
    return [(d, *(x * s for x in v)) for d, *v in out]


def ema(vals, n):
    a, e, out = 2 / (n + 1), vals[0], []
    for v in vals:
        e = a * v + (1 - a) * e; out.append(e)
    return out


def mid(hs, ls, i, n):
    return None if i < n - 1 else (max(hs[i - n + 1:i + 1]) + min(ls[i - n + 1:i + 1])) / 2


def run(L, S, start, end, budget, tp=1.07, fast=10, slow=20):
    days = [r[0] for r in L]; Sm = {r[0]: r[1:] for r in S}
    o_, h_, l_, c_ = ([r[k] for r in L] for k in (1, 2, 3, 4))
    ef, es = ema(c_, fast), ema(c_, slow)
    tk = [mid(h_, l_, i, 9) for i in range(len(days))]; kj = [mid(h_, l_, i, 26) for i in range(len(days))]
    sa = [(a + b) / 2 if a is not None and b is not None else None for a, b in zip(tk, kj)]
    sb = [mid(h_, l_, i, 52) for i in range(len(days))]
    pos = {"L": [0, 0.0], "S": [0, 0.0]}
    st = {k: dict(buys=0, flips=0, tps=0, ichi=0, real=0.0) for k in pos}
    peak_cost, rows, paused_days = 0.0, [], 0
    afford = lambda p: int(budget // (p * FX))
    for i, d in enumerate(days):
        if not (start <= d <= end) or d not in Sm:
            continue
        o, h, l, c = o_[i], h_[i], l_[i], c_[i]; so, sh_, sl, sc = Sm[d]
        bars = {"L": (o, h, l, c), "S": (so, sh_, sl, sc)}
        tp_today = set()
        if afford(o) >= 1:                                                  # 장중 익절 (정지 아니면)
            for k in pos:
                n, cost = pos[k]
                if n:
                    bo, bh, bl, bc = bars[k]; tgt = cost / n * tp
                    if bh >= tgt:
                        px = max(tgt, bo); st[k]["real"] += px * n * (1 - FEE) - cost; pos[k] = [0, 0.0]; st[k]["tps"] += 1; tp_today.add(k)
        if afford(c) < 1:                                                   # 15:30 정지·홀딩
            paused_days += 1
            n, cost = pos["L"]
            if n and i >= 8:
                tenkan = (max(h_[i - 8:i] + [c]) + min(l_[i - 8:i] + [c])) / 2
                j = i - 26
                cb = min(sa[j], sb[j]) if j >= 0 and sa[j] is not None and sb[j] is not None else None
                if c < tenkan or (cb is not None and c < cb):
                    st["L"]["real"] += c * n * (1 - FEE) - cost; pos["L"] = [0, 0.0]; st["L"]["ichi"] += 1
        else:
            bull = ef[i] > es[i]
            for k, want in (("L", bull), ("S", not bull)):
                if k in tp_today:
                    continue
                px = bars[k][3]; n, cost = pos[k]
                if want:
                    q = afford(c) if k == "L" else int(c // sc)
                    if q >= 1:
                        pos[k] = [n + q, cost + px * q * (1 + FEE)]; st[k]["buys"] += 1
                elif n:
                    st[k]["real"] += px * n * (1 - FEE) - cost; pos[k] = [0, 0.0]; st[k]["flips"] += 1
        cost_now = pos["L"][1] + pos["S"][1]; peak_cost = max(peak_cost, cost_now)
        val = c * pos["L"][0] + sc * pos["S"][0]
        rows.append((d, sum(x["real"] for x in st.values()) + val - cost_now, cost_now, val))
    pnl = rows[-1][1]
    worst = min(((v - k) / k for _, _, k, v in rows if k > 0), default=0.0)
    return dict(rows=rows, pnl=pnl, peak=peak_cost, ret=pnl / peak_cost if peak_cost else 0.0, worst=worst, st=st, paused=paused_days,
                start=rows[0][0], end=rows[-1][0], pos={k: v[0] for k, v in pos.items()},
                bh=c_[[x for x in range(len(days)) if days[x] <= end][-1]] / c_[[x for x in range(len(days)) if days[x] >= start][0]] - 1)


if __name__ == "__main__":
    sym = sys.argv[1] if len(sys.argv) > 1 else "TSLA"
    budgets = [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "450000,600000,700000").split(",")]
    tps = [float(x) for x in (sys.argv[3] if len(sys.argv) > 3 else "1.05,1.07,1.10,1.15,1.20,9.99").split(",")]
    L = load(sym)
    short = sys.argv[4] if len(sys.argv) > 4 else None                     # 실제 인버스 일봉이 있으면 사용 (예: METD)
    S = load_kiwoom(short) if short and (ROOT / f"qt/{short.lower()}_daily.json").exists() else inverse(L)
    for lab, (a, b) in {"2025": ("20250101", "20251231"), "2026": ("20260101", "20261231"), "2025~2026": ("20250101", "20261231")}.items():
        for bud in budgets:
            for tp in tps:
                r = run(L, S, a, b, bud, tp); s = r["st"]
                print(lab, bud, tp, r["start"], r["end"], "peak", round(r["peak"]), "pnl", round(r["pnl"]), "ret", round(r["ret"] * 100, 1),
                      "worst", round(r["worst"] * 100, 1), "paused", r["paused"],
                      "L", s["L"]["buys"], s["L"]["flips"], s["L"]["tps"], s["L"]["ichi"], round(s["L"]["real"]),
                      "S", s["S"]["buys"], s["S"]["flips"], s["S"]["tps"], round(s["S"]["real"]), r["pos"], "bh", round(r["bh"] * 100, 1))
