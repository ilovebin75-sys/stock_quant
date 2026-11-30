"""CIS전략 백테스트 (나스닥 30). 일봉 근사, 수수료 0.25%(편도), 환율 1,400원.
신호(D-1 종가): 전날 종가<=SMA20, D-1 종가>SMA20 (20일선 돌파 마감) AND SMA50(D-1) > SMA50(D-2).
점수: D-1 몸통>D-2 몸통 / D-1 거래량>=D-2x1.5 / D-1 윗꼬리<=D-1 몸통x30%. 0점 매수 없음.
매수: D일 시가, 예산 3점 100만/2점 50만/1점 25만원 안 최대 주수.
손절: 보유 중 저가 < D-1 저가 -> 그 가격(시가가 더 낮으면 시가)에 매도 (장중 5분 확인 근사).
익절: 매수일부터 종가가 SMA10 위->아래로 내려간 것이 2번째인 날 종가 매도.
같은 종목은 팔기 전까지 재매수 없음."""
import json, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEE, FX = 0.0025, 1400
UNI = ["NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "AVGO", "META", "TSLA", "ASML", "COST", "MU", "PLTR", "AMD", "NFLX",
       "CSCO", "AZN", "LRCX", "AMAT", "INTC", "TMUS", "KLAC", "LIN", "SHOP", "PEP", "APP", "ISRG", "AMGN", "TXN",
       "QCOM", "CRWD"]


def load(sym, last_complete="20261120"):
    raw = json.load(open(ROOT / f"qt/{sym.lower()}_daily.json"))["result_list"]
    f = lambda v: float(str(v).replace(",", "").strip().lstrip("+-") or 0)
    rows = sorted((str(r["dt"]).strip(), f(r["open_pric"]), f(r["high_pric"]), f(r["low_pric"]), f(r["cur_prc"]),
                   f(r.get("acc_trde_qty", 0))) for r in raw if str(r["dt"]).strip() <= last_complete)
    out = [list(r) for r in rows]
    for i in range(1, len(out)):                                     # 분할/병합 보정
        k = out[i][1] / out[i - 1][4] if out[i - 1][4] else 1
        if k < 0.6 or k > 1.6:
            m = round(k) if k > 1 else 1 / round(1 / k)
            for j in range(i):
                out[j][1:5] = [x * m for x in out[j][1:5]]; out[j][5] /= m
    return out


def sma(c, n, i):
    return None if i < n - 1 else sum(c[i - n + 1:i + 1]) / n


def run(sym, start="20250101", end="20261231", budgets=(250000, 500000, 1000000), wick=0.30, volx=1.5, tp_cross=2, min_score=1, stop_buf=0.0):
    b = load(sym); d = [x[0] for x in b]; o, h, l, c, v = ([x[k] for x in b] for k in (1, 2, 3, 4, 5))
    trades, i, n = [], 2, len(b)
    while i < n:
        if d[i] < start or d[i] > end:
            i += 1; continue
        p1, p2 = i - 1, i - 2
        s20a, s20b, s50a, s50b = sma(c, 20, p1), sma(c, 20, p2), sma(c, 50, p1), sma(c, 50, p2)
        if None in (s20a, s20b, s50a, s50b) or not (c[p2] <= s20b and c[p1] > s20a and s50a > s50b):
            i += 1; continue
        body1, body2 = abs(c[p1] - o[p1]), abs(c[p2] - o[p2])
        upw = h[p1] - max(o[p1], c[p1])
        score = (body1 > body2) + (v[p2] > 0 and v[p1] >= v[p2] * volx) + (body1 > 0 and upw <= body1 * wick)
        if score < max(1, min_score):
            i += 1; continue
        px = o[i]; qty = int(budgets[score - 1] // (px * FX))
        if qty < 1:
            i += 1; continue
        stop, crosses, j, exit_ = l[p1] * (1 - stop_buf), 0, i, None
        while j < n:
            if l[j] < stop:                                              # 손절 (매수일 장중 포함)
                exit_ = (j, min(stop, o[j]) if j > i else min(stop, max(l[j], stop)), "STOP"); break
            s10, s10p = sma(c, 10, j), sma(c, 10, j - 1)
            if s10 and s10p and c[j - 1] > s10p and c[j] <= s10:
                crosses += 1
                if crosses >= tp_cross:
                    exit_ = (j, c[j], f"MA10x{tp_cross}"); break
            j += 1
        if exit_ is None:
            exit_ = (n - 1, c[-1], "OPEN")
        ej, ep, why = exit_
        cost = px * qty * (1 + FEE); proc = ep * qty * (1 - FEE)
        trades.append(dict(sym=sym, score=score, buy=d[i], sell=d[ej], days=ej - i + 1, qty=qty, buy_px=px, sell_px=ep,
                           cost=cost, pnl=proc - cost, why=why))
        i = ej + 1                                                        # 판 다음 날부터 새 신호
    return trades


def peak_invested(trades):
    ev = defaultdict(float)
    for t in trades:
        ev[t["buy"]] += t["cost"]; ev[t["sell"] + "z"] -= t["cost"]
    cur = mx = 0.0
    for k in sorted(ev):
        cur += ev[k]; mx = max(mx, cur)
    return mx


def summary(tr, label=""):
    if not tr:
        return f"{label} 거래 없음"
    pnl = sum(t["pnl"] for t in tr); win = sum(1 for t in tr if t["pnl"] > 0); pk = peak_invested(tr)
    return (f"{label} 거래 {len(tr)} 승률 {win / len(tr) * 100:.0f}% 손익 ${pnl:,.0f} 최대투입 ${pk:,.0f} "
            f"수익률 {pnl / pk * 100 if pk else 0:.1f}% 평균보유 {sum(t['days'] for t in tr) / len(tr):.1f}일")


if __name__ == "__main__":
    allt = []
    for s in UNI:
        allt += run(s)
    json.dump(allt, open(ROOT / "qt/bt/cis_trades.json", "w"))
    print(summary(allt, "전체"))
    for y in ("2025", "2026"):
        print(summary([t for t in allt if t["buy"].startswith(y)], y))
    for sc in (3, 2, 1):
        print(summary([t for t in allt if t["score"] == sc], f"{sc}점"))
    for w in ("STOP", "MA10x2", "OPEN"):
        tr = [t for t in allt if t["why"] == w]
        print(w, len(tr), f"${sum(t['pnl'] for t in tr):,.0f}", f"평균 {sum(t['pnl']/t['cost'] for t in tr)/max(1,len(tr))*100:.1f}%")
    per = sorted(((sum(t["pnl"] for t in allt if t["sym"] == s), s, sum(1 for t in allt if t["sym"] == s)) for s in UNI), reverse=True)
    print("종목별", [(s, n, round(p)) for p, s, n in per])
