"""NQ60 전략 백테스트 (나스닥 시총 상위 60, 키움 일봉 qt/<sym>_daily.json, 액면분할 자동 보정).
진입: D일 종가가 EMA20 을 아래->위로 돌파 마감. D+1일 마감 30분 전(=그날 종가로 근사) 현재가 > EMA20 이고 > EMA55 이면 1차 매수.
  1주 가격 > 50만원(환율 1400) 이면 제외. 매수 수량 = 50만원 안 최대 주수.
N: 차수마다 그 매수 시점 기준 직전 20일 '|전일 대비 종가 변화|' 평균 (달러). 1차=그날 종가까지 20일, 장중 추가 매수=전날 종가까지 20일.
  그 차수 손절가 = 매수가 - 2N, 다음 추가 매수가 = 매수가 + N/2 (각자 자기 N 사용).
추가 매수: 마지막 매수가 + N/2 에 닿을 때마다(장중) 50만원 안 최대 주수, 최대 4차까지.
손절: 차수마다 그 차수 매수가 - 2N 에 닿으면(장중) 그 차수만 손절. 손절이 한 번 나온 포지션은 추가 매수 없음.
익절(청산): 매수 다음 날부터 마감 30분 전(=종가) 현재가 < EMA10 이면 남은 전량 매도.
장중 순서: 양봉이면 시가->저가->고가->종가, 음봉이면 시가->고가->저가->종가. 갭이면 시가 체결. 수수료 0.25%.
사용: python3 -m qt.bt.bt_nq60 [시작 YYYYMMDD] [끝 YYYYMMDD]"""
import json, sys
from datetime import date
from pathlib import Path
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits

ROOT = Path(__file__).resolve().parents[1]
FEE, FX = 0.0025, 1400.0
UNIT_KRW, MAX_PX_KRW, MAX_UNITS = 500000.0, 500000.0, 4
ADD_K, STOP_K = 0.5, 2.0   # 추가 매수 간격 = ADD_K x N, 손절 = 매수가 - STOP_K x N
VAR_N = True
MKT_FILTER = None   # None: 시장 필터 없음 / dict(date -> bool): 그날 QQQ 가 EMA55 위일 때만 1차 진입      # True: 차수마다 그 시점 N 재계산 (2026-11-29 결정), False: 1차 N 고정
TOP60 = ["AAPL", "NVDA", "MSFT", "GOOGL", "AMZN", "SPCX", "AVGO", "META", "TSLA", "WMT", "ASML", "COST", "PLTR", "CSCO", "INTC",
         "AMAT", "LRCX", "TXN", "PANW", "NFLX", "AMGN", "LIN", "CRWD", "GILD", "ARM", "KLAC", "PEP", "ADI", "SHOP", "QCOM",
         "TMUS", "ISRG", "MRVL", "VRTX", "APP", "SNDK", "ADP", "SBUX", "STX", "BKNG", "PDD", "WDC", "ABNB", "MAR", "CEG",
         "REGN", "CSX", "ADBE", "FTNT", "INTU", "MNST", "MRNA", "CTAS", "CMCSA", "CDNS", "SNPS", "MDLZ", "MELI", "DASH", "ROST"]


def ema(v, n):
    a, out, e = 2 / (n + 1), [], None
    for x in v:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def load(sym):
    p = ROOT / f"{sym.lower()}_daily.json"
    if not p.exists():
        return None
    b, _ = adjust_splits(load_bars(p))
    return [(x["d"], float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"])) for x in b]


def qty(px):
    return int(UNIT_KRW // (px * FX))


def sim(sym, bars, start, end):
    d = [x[0] for x in bars]; c = [x[4] for x in bars]
    e10, e20, e55 = ema(c, 10), ema(c, 20), ema(c, 55)
    trades, units, pos = [], [], None          # units: [buy_px, qty, stop, cost]
    daily = {}                                 # date -> (realized_delta, open_cost, open_value)
    real = 0.0
    for i in range(56, len(bars)):
        dd, o, h, l, cl = bars[i]
        if dd > end:
            break
        r0 = real
        if pos is not None and dd >= start:
            # 장중 경로
            path = [o, l, h, cl] if cl >= o else [o, h, l, cl]
            prev = o
            for k, p in enumerate(path):
                lo, hi = (min(prev, p), max(prev, p)) if k else (o, o)
                # 손절 (높은 손절가 = 나중 차수부터)
                for u in sorted(units, key=lambda u: -u[2]):
                    if u in units and lo <= u[2]:
                        fill = o if k == 0 else u[2]
                        real += fill * u[1] * (1 - FEE) - u[3]; units.remove(u); pos["stops"] += 1; pos["stopped"] = True
                        pos["pnl"] += fill * u[1] * (1 - FEE) - u[3]
                # 추가 매수
                while units and not pos["stopped"] and pos["n_units"] < MAX_UNITS and hi >= pos["next_add"]:
                    fill = o if k == 0 else pos["next_add"]
                    q = qty(fill)
                    if q < 1 or fill * FX > MAX_PX_KRW:
                        break
                    Ni = sum(abs(c[j] - c[j - 1]) for j in range(i - 20, i)) / 20 if VAR_N else pos["N"]
                    units.append([fill, q, fill - STOP_K * Ni, fill * q * (1 + FEE)]); pos["n_units"] += 1
                    pos["next_add"] = fill + Ni * ADD_K; pos["peak_units"] = max(pos["peak_units"], len(units))
                prev = p
            # 마감 30분 전 EMA10 이탈 청산
            if units and cl < e10[i]:
                for u in units:
                    real += cl * u[1] * (1 - FEE) - u[3]; pos["pnl"] += cl * u[1] * (1 - FEE) - u[3]
                units = []; pos["exit"] = "EMA10"
            if not units:
                pos["end"] = dd; trades.append(pos); pos = None
        # 진입 (전날 EMA20 돌파 마감 -> 오늘 종가 무렵 조건)
        elif pos is None and start <= dd and c[i - 1] > e20[i - 1] and c[i - 2] <= e20[i - 2]:
            if cl > e20[i] and cl > e55[i] and cl * FX <= MAX_PX_KRW and qty(cl) >= 1 and (MKT_FILTER is None or MKT_FILTER.get(dd, False)):
                N = sum(abs(c[j] - c[j - 1]) for j in range(i - 19, i + 1)) / 20
                q = qty(cl)
                units = [[cl, q, cl - STOP_K * N, cl * q * (1 + FEE)]]
                pos = dict(sym=sym, start=dd, N=N, n_units=1, next_add=cl + N * ADD_K, stops=0, stopped=False, pnl=0.0,
                           peak_units=1, exit="STOP", entry=cl)
        oc = sum(u[3] for u in units); ov = sum(cl * u[1] for u in units)
        if dd >= start:
            daily[dd] = (real - r0, oc, ov)
    if pos is not None:
        pos["end"] = None; pos["exit"] = "OPEN"; pos["pnl"] += sum(bars[-1][4] * u[1] * (1 - FEE) - u[3] for u in units)
        trades.append(pos)
    return trades, daily


def run(start, end, syms=TOP60):
    allt, days, missing = [], {}, []
    for s in syms:
        b = load(s)
        if b is None:
            missing.append(s); continue
        t, dl = sim(s, b, start, end)
        allt += t
        for k, v in dl.items():
            a = days.setdefault(k, [0.0, 0.0, 0.0]); a[0] += v[0]; a[1] += v[1]; a[2] += v[2]
    real, peak_cost, pk, mdd, rows = 0.0, 0.0, float("-inf"), 0.0, []
    for k in sorted(days):
        r, oc, ov = days[k]; real += r
        eq = real + ov - oc; peak_cost = max(peak_cost, oc)
        pk = max(pk, eq); mdd = max(mdd, pk - eq); rows.append((k, eq, oc))
    pnl = rows[-1][1] if rows else 0.0
    closed = [t for t in allt if t["exit"] != "OPEN"]
    wins = sum(1 for t in closed if t["pnl"] > 0)
    return dict(pnl=pnl, peak=peak_cost, ret=pnl / peak_cost if peak_cost else 0, mdd=mdd, trades=len(allt), closed=len(closed),
                win=wins / len(closed) if closed else 0, stops=sum(t["stops"] for t in allt),
                stop_exit=sum(1 for t in closed if t["exit"] == "STOP"), ema_exit=sum(1 for t in closed if t["exit"] == "EMA10"),
                units={k: sum(1 for t in allt if t["peak_units"] == k) for k in range(1, 5)}, missing=missing, list=allt,
                end=rows[-1][0] if rows else None)


if __name__ == "__main__":
    for lab, s, e in (("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026", date(2026, 1, 1), date(2026, 12, 31)),
                      ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))):
        r = run(s, e)
        print(lab, "끝", r["end"], "거래", r["trades"], "승률%", round(r["win"] * 100, 1), "손절(차수)", r["stops"],
              "손절로끝", r["stop_exit"], "EMA10청산", r["ema_exit"], "최대차수분포", r["units"],
              "최대동시투입$", round(r["peak"]), "손익$", round(r["pnl"]), "수익률%", round(r["ret"] * 100, 1), "MDD$", round(r["mdd"]))
    print("일봉 없음:", r["missing"])


def qqq_filter(n=55):
    """data/QQQ.csv(일봉) 또는 qt/qqq_daily.json -> {date: 그날 종가 > EMA(n)}."""
    import csv
    from datetime import datetime
    j = ROOT / "qqq_daily.json"
    if j.exists():
        b = load("QQQ"); ds = [x[0] for x in b]; cs = [x[4] for x in b]
    else:
        rows = list(csv.DictReader(open(ROOT.parent / "data/QQQ.csv", encoding="utf-8-sig")))
        ds = [datetime.strptime(r["Date"], "%Y-%m-%d").date() for r in rows]; cs = [float(r["Close"]) for r in rows]
    e = ema(cs, n)
    return {d: c > x for d, c, x in zip(ds, cs, e)}, ds[-1]
