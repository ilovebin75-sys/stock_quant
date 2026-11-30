"""NQ60 실전 규칙 그대로 백테스트 (2026-11-29 k2 설정 기준).
bt_nq60.py 와 다른 점: (1) 종목 = 2026-11-29 Nasdaq 시가총액 순위 상위 60에서 TSLA·PLTR·SPCX 제외(57개),
(2) 하루 신규 진입 2종목까지, 조건 맞는 종목이 여럿이면 시가총액 순위가 높은 종목부터, (3) 모든 종목을 날짜 순으로 함께 진행.
나머지 규칙은 같다: 1차 = 전날 EMA20 돌파 마감 + 그날 종가 > EMA20·EMA55, 1주 <= 50만원, 50만원 안 최대 주수.
추가 = 직전 차수가 + 0.5N, 손절 = 차수 매수가 - 3N (N 은 차수마다 그 시점 20일 평균 변화), 청산 = 다음 날부터 종가 < EMA10.
장중 순서: 양봉 시가->저가->고가->종가, 음봉 시가->고가->저가->종가. 수수료 0.25%, 환율 1400.
사용: python3 -m qt.bt.bt_nq60_live [하루진입수(기본 2)]"""
import sys
from datetime import date
from qt.bt.bt_nq60 import ema, load, qty, FEE, FX

RANK = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "AVGO", "WMT", "MU", "AMD", "ASML", "COST", "CSCO", "INTC", "PANW",
        "TXN", "AMGN", "AMAT", "NFLX", "LIN", "LRCX", "CRWD", "GILD", "PEP", "QCOM", "KLAC", "ARM", "SHOP", "TMUS", "ADI",
        "ISRG", "VRTX", "APP", "ADP", "PDD", "SBUX", "MRVL", "STX", "BKNG", "WDC", "SNDK", "MAR", "ABNB", "REGN", "FTNT",
        "CSX", "CMCSA", "MRNA", "ADBE", "CTAS", "MDLZ", "CEG", "CDNS", "MNST", "SNPS", "MELI", "ORLY"]
UNIT, MAXPX, MAXU, ADD_K, STOP_K = 500000.0, 500000.0, 4, 0.5, 3.0


def nwin(c, i):
    return sum(abs(c[j] - c[j - 1]) for j in range(i - 19, i + 1)) / 20


class S:
    def __init__(self, sym, bars):
        self.sym, self.b = sym, bars
        self.c = [x[4] for x in bars]
        self.e10, self.e20, self.e55 = ema(self.c, 10), ema(self.c, 20), ema(self.c, 55)
        self.ix = {x[0]: i for i, x in enumerate(bars)}
        self.units, self.pos, self.trades = [], None, []


def run(start, end, max_entries=2):
    syms = [S(s, b) for s in RANK if (b := load(s))]
    missing = [s for s in RANK if s not in {x.sym for x in syms}]
    days = sorted({x[0] for s in syms for x in s.b if start <= x[0] <= end})
    real, peak, pk, mdd, rows = 0.0, 0.0, float("-inf"), 0.0, []
    stats = dict(entries=0, skipped_cap=0, stops=0, adds=0)
    for dd in days:
        cands = []
        for s in syms:
            i = s.ix.get(dd)
            if i is None or i < 56:
                continue
            o, h, l, cl = s.b[i][1:5]
            if s.pos is not None:
                p = s.pos
                path = [o, l, h, cl] if cl >= o else [o, h, l, cl]
                prev = o
                for k, px in enumerate(path):
                    lo, hi = (min(prev, px), max(prev, px)) if k else (o, o)
                    for u in sorted(s.units, key=lambda u: -u[2]):
                        if u in s.units and lo <= u[2]:
                            fill = o if k == 0 else u[2]
                            pnl = fill * u[1] * (1 - FEE) - u[3]; real += pnl; p["pnl"] += pnl
                            s.units.remove(u); p["stopped"] = True; stats["stops"] += 1
                    while s.units and not p["stopped"] and p["n"] < MAXU and hi >= p["next"]:
                        fill = o if k == 0 else p["next"]
                        q = qty(fill)
                        if q < 1 or fill * FX > MAXPX:
                            break
                        Ni = sum(abs(s.c[j] - s.c[j - 1]) for j in range(i - 20, i)) / 20
                        s.units.append([fill, q, fill - STOP_K * Ni, fill * q * (1 + FEE)])
                        p["n"] += 1; p["next"] = fill + ADD_K * Ni; stats["adds"] += 1
                    prev = px
                if s.units and cl < s.e10[i]:
                    for u in s.units:
                        pnl = cl * u[1] * (1 - FEE) - u[3]; real += pnl; p["pnl"] += pnl
                    s.units = []
                if not s.units:
                    p["end"] = dd; s.trades.append(p); s.pos = None
            elif s.c[i - 1] > s.e20[i - 1] and s.c[i - 2] <= s.e20[i - 2] and cl > s.e20[i] and cl > s.e55[i] \
                    and cl * FX <= MAXPX and qty(cl) >= 1:
                cands.append(s)
        # 하루 신규 진입: 시가총액 순위 높은 종목부터 max_entries 개
        for n, s in enumerate(cands):                       # cands 는 이미 RANK 순서
            if n >= max_entries:
                stats["skipped_cap"] += 1; continue
            i = s.ix[dd]; cl = s.c[i]; N = nwin(s.c, i); q = qty(cl)
            s.units = [[cl, q, cl - STOP_K * N, cl * q * (1 + FEE)]]
            s.pos = dict(sym=s.sym, start=dd, n=1, next=cl + ADD_K * N, stopped=False, pnl=0.0)
            stats["entries"] += 1
        oc = sum(u[3] for s in syms for u in s.units)
        ov = sum(s.c[s.ix[dd]] * u[1] for s in syms if dd in s.ix for u in s.units)
        eq = real + ov - oc; peak = max(peak, oc); pk = max(pk, eq); mdd = max(mdd, pk - eq); rows.append((dd, eq))
    allt = [t for s in syms for t in s.trades]
    for s in syms:                                          # 끝까지 보유 중인 포지션
        if s.pos is not None:
            allt.append({**s.pos, "end": None})
    wins = sum(1 for t in allt if t.get("end") and t["pnl"] > 0); closed = sum(1 for t in allt if t.get("end"))
    pnl = rows[-1][1] if rows else 0.0
    return dict(pnl=pnl, peak=peak, ret=pnl / peak if peak else 0, mdd=mdd, end=rows[-1][0] if rows else None,
                win=wins / closed if closed else 0, trades=len(allt), missing=missing, **stats)


if __name__ == "__main__":
    me = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    for lab, s, e in (("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026", date(2026, 1, 1), date(2026, 12, 31)),
                      ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))):
        r = run(s, e, me)
        print(lab, "끝", r["end"], "거래", r["trades"], "승률%", round(r["win"] * 100, 1), "진입", r["entries"], "2종목제한으로빠짐", r["skipped_cap"],
              "추가", r["adds"], "손절(차수)", r["stops"], "최대동시투입$", round(r["peak"]), "손익$", round(r["pnl"]),
              "수익률%", round(r["ret"] * 100, 1), "MDD$", round(r["mdd"]))
    print("일봉 없음:", r["missing"])
