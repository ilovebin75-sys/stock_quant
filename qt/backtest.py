#!/usr/bin/env python3
"""일봉 기반 백테스트: 실제 전략 클래스(qt.strategies.qqqm / qld / tqqq)의 주문 계획을 그대로 사용한다.

근사 가정(일봉 한계):
- S/B(지정가)는 장 초반(09:46)에 시가 기준으로 계획하고, 그날 고가/저가로 체결 여부를 판단한다.
  매수 지정가: 시가<=가격이면 시가 체결, 아니면 저가<=가격-haircut 일 때 가격에 체결 / 매도 지정가는 반대로 고가 기준.
  haircut 은 "호가에 닿기만 하고 체결은 안 되는" 경우를 줄이는 보수 옵션(기본 0 = 낙관적).
- A(LOC)는 종가로 체결(한도가 종가 위라 항상 체결). 계획은 15:35 시점 종가를 호가로 사용.
- 현금은 충분하다고 가정, 수수료/세금/배당 미반영(기본), 미수정 종가 사용.
- 익절 매도 수량은 보유의 20%(최소 1주, 전략 설정 tp_sell_fraction), 추세/EMA 는 쓰지 않음.
- 사이클: 첫날이 1회차, 사이클 길이(전략별: QQQM 40, QLD 20, TQQQ 40) 다음날이 새 1회차 (1회차는 A 만, B 는 2회차부터). 익절은 한 사이클에 1회만, 익절해도 회차는 초기화하지 않음. 익절 체결일에는 장 마감 A 도 내지 않음(B 는 장 초반에 이미 접수된 것으로 봄).
"""
import argparse
import json
import math
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from .core.common import NY, CENT
from .core.indicators import rsi_wilder
from .core.types import Ctx
from .strategies import load_strategy

D = Decimal


def load_bars(path):
    raw = json.loads(Path(path).read_text())
    rows = raw["result_list"] if isinstance(raw, dict) else raw
    bars = {}
    for r in rows:
        d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
        f = lambda k: D(str(r[k]).replace(",", "").strip().lstrip("+-"))
        bars[d] = {"d": d, "o": f("open_pric"), "h": f("high_pric"), "l": f("low_pric"), "c": f("cur_prc")}
    return [bars[k] for k in sorted(bars)]


def default_strategy(sc_extra=None):
    sc = {"symbol": "QQQM", "exchange": "NASDAQ", "params": {}, "initial_position": {"shares": 0, "avg_cost": "0"}}
    sc.update(sc_extra or {})
    return load_strategy("qqqm", sc)


def xirr(flows):
    """flows: [(date, amount)] — 연환산 내부수익률(이분법). 해가 없으면 None."""
    if not flows or all(a >= 0 for _, a in flows) or all(a <= 0 for _, a in flows):
        return None
    t0 = flows[0][0]
    f = lambda r: sum(float(a) / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)
    lo, hi = -0.99, 20.0
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def simulate(bars, strategy=None, *, init_shares=1, slots=("A", "B", "S"), haircut=D("0"), fee_rate=D("0"),
             min_bars=90, max_notional=None, max_total_cost=None):
    st = strategy or default_strategy()
    a20, a60 = D(2) / 21, D(2) / 61
    shares, cost = 0, D("0")
    flows, rows, trades = [], [], []
    cum_in, e20, e60, n_done = D("0"), None, None, 0
    m_ef = m_es = m_sg = None                              # MACD(12,26,9) 상태 (TQQQ 첫 진입 조건용)
    m_af, m_as, m_ag = D(2) / 13, D(2) / 27, D(2) / 10
    counts = {"A": 0, "B": 0, "S": 0}
    skipped = {"A": 0, "B": 0}
    skipped_total = 0                                      # 총 매입금액 한도(max_total_cost)로 못 낸 매수 횟수
    realized = D("0")
    cycle_len = st.cycle_len
    ever_bought = bool(init_shares)                        # 매수가 한 번이라도 나갔는지 (첫 진입 RSI 조건 판정용)
    first_buy = None
    in_market = 0
    prev_c = None
    close_hist = []                                          # 종가 이력 (200일 단순이평용)
    rsi_prev, rsi_ag, rsi_al, rsi_n = None, None, None, 0   # RSI(14) 증분 계산 (core.indicators.rsi_wilder 와 같은 수식)
    rsi_alpha = D(1) / 14
    if init_shares:
        px = bars[0]["o"]                                  # 시드 포지션: 첫날 시가에 보유 시작
        shares, cost = init_shares, px * init_shares
        flows.append((bars[0]["d"], -cost)); cum_in += cost

    cycle_day = 1                                          # 첫날 = 1회차 (첫 자동매수일)
    hist = []                                              # 저널 행 모사 (TSLL 처럼 체결 이력으로 회차를 세는 전략용)
    sells_in_cycle = 0                                     # 이번 사이클에서 익절이 체결된 횟수 (사이클당 1회만 익절)

    def mk(d, t, price, trend, filled_today=frozenset()):
        avg = (cost / shares).quantize(CENT) if shares else D("0")
        now = datetime.combine(d, t, tzinfo=NY)
        return Ctx(now_ny=now, session_open=datetime.combine(d, time(9, 30), tzinfo=NY),
                   session_close=datetime.combine(d, time(16, 0), tzinfo=NY), cycle_no=1, cycle_day=cycle_day, filled_sells_this_cycle=sells_in_cycle, filled_slots_today=set(filled_today), ever_bought=ever_bought,
                   shares=shares, avg_cost=avg, ask=price, bid=price, last_price=price, trend=trend, history_rows=list(hist))

    for b in bars:
        d, o, h, l, c = b["d"], b["o"], b["h"], b["l"], b["c"]
        sold_today = False
        trend = None
        if prev_c is not None:
            rsi = None
            if rsi_n >= 14:
                rsi = D(100) if rsi_al == 0 and rsi_ag > 0 else (D(50) if rsi_al == 0 else D(100) - D(100) / (1 + rsi_ag / rsi_al))
            trend = {"previous_close": prev_c, "rsi14": rsi,
                     "ema20": e20 if n_done >= min_bars else None, "ema60": e60 if n_done >= min_bars else None,
                     "macd": (m_ef - m_es) if n_done >= 35 else None, "macd_signal": m_sg if n_done >= 35 else None,
                     "sma200": (sum(close_hist[-200:]) / 200) if len(close_hist) >= 200 else None}

        def buy(px, qty, slot):
            nonlocal shares, cost, cum_in, ever_bought, first_buy, skipped_total
            amt = px * qty * (1 + fee_rate)
            if max_total_cost is not None and cost + amt > max_total_cost:
                skipped_total += 1                          # 총 매입금액 한도: 이 매수는 나가지 않음
                return
            ever_bought = True
            if first_buy is None:
                first_buy = d
            shares += qty; cost += amt; cum_in += amt
            flows.append((d, -amt)); counts[slot] += 1
            hist.append({"trading_day": d.strftime("%Y%m%d"), "slot": slot, "side": "BUY", "filled_qty": qty, "state": "FILLED"})
            trades.append({"date": d, "slot": slot, "side": "BUY", "px": px, "qty": qty, "shares_after": shares})

        def sell(px, qty, slot="S"):
            nonlocal shares, cost, cum_in, realized, sold_today
            qty = min(qty, shares)
            if qty <= 0:
                return
            sold_today = True
            avg = cost / shares
            amt = px * qty * (1 - fee_rate)
            realized += (px - avg) * qty
            shares -= qty; cost = avg * shares
            cum_in -= amt
            flows.append((d, amt)); counts["S"] += 1
            hist.append({"trading_day": d.strftime("%Y%m%d"), "slot": slot, "side": "SELL", "filled_qty": qty, "state": "FILLED"})
            trades.append({"date": d, "slot": slot, "side": "SELL", "px": px, "qty": qty, "shares_after": shares,
                           "avg": avg})

        # 장 초반: S, B (시가 기준 계획, 하루 범위로 체결 판단)
        for p in [x for x in st.plan_orders(mk(d, time(9, 46), o, trend)) if x.slot in ("S", "B") and x.slot in slots]:
            if p.side == "BUY" and max_notional is not None and p.price * p.qty > max_notional:
                skipped[p.slot] += 1                       # 실전과 같은 주문당 한도(가격 x 수량) 초과: 주문 안 나감
                continue
            if p.side == "SELL":
                if o >= p.price:
                    sell(o, p.qty)
                elif h >= p.price + haircut:
                    sell(p.price, p.qty)
            else:
                if o <= p.price:
                    buy(o, p.qty, p.slot)
                elif l <= p.price - haircut:
                    buy(p.price, p.qty, p.slot)
        # 장 마감 직전: A (LOC)
        if "A" in slots:
            for p in [x for x in st.plan_orders(mk(d, time(15, 35), c, trend, {"S"} if sold_today else frozenset()))
                      if x.slot in ("A", "L")]:                              # 익절 체결일에는 A 도 없음. L = 손절(TSLL)
                if p.slot == "L":
                    if c >= p.price:
                        sell(c, p.qty, "L")                                  # 손절: 종가 부근 즉시체결용 지정가 -> 종가에 전량 매도
                    continue
                if max_notional is not None and p.price * p.qty > max_notional:
                    skipped["A"] += 1
                    continue
                if c <= p.price:
                    buy(c, p.qty, "A")
        value = c * shares
        net_pnl = value - cum_in                       # 평가금액 - 순투입액(매수-매도 현금흐름)
        rows.append({"date": d, "close": c, "shares": shares, "avg": (cost / shares) if shares else D("0"),
                     "value": value, "net_in": cum_in, "pnl": net_pnl, "cost": cost})
        if shares > 0:
            in_market += 1
        if prev_c is not None:                                          # RSI 증분 갱신: 오늘 종가까지 반영 (내일의 '전일 RSI')
            delta = c - prev_c
            g, l_ = (delta if delta > 0 else D(0)), (-delta if delta < 0 else D(0))
            if rsi_n == 0:
                rsi_ag, rsi_al = g, l_
            else:
                rsi_ag = rsi_ag + rsi_alpha * (g - rsi_ag)
                rsi_al = rsi_al + rsi_alpha * (l_ - rsi_al)
            rsi_n += 1
        prev_c = c
        close_hist.append(c)
        if sold_today:
            sells_in_cycle += 1
        if not ever_bought:
            cycle_day, sells_in_cycle = 1, 0                            # 첫 매수 전(RSI 대기)에는 1회차로 대기: 첫 매수일이 1회차
        elif sold_today and st.tp_resets_cycle:
            cycle_day, sells_in_cycle = 1, 0                            # TQQQ: 익절 체결 다음 거래일 = 새 1회차
        else:
            cycle_day = cycle_day % cycle_len + 1                       # 익절해도 초기화 없음, 사이클 길이 다음날 = 새 1회차
            if cycle_day == 1:
                sells_in_cycle = 0                                      # 새 사이클: 익절 기회가 다시 생김
        e20 = c if e20 is None else a20 * c + (1 - a20) * e20
        e60 = c if e60 is None else a60 * c + (1 - a60) * e60
        if m_ef is None:
            m_ef = m_es = c; m_sg = D(0)
        else:
            m_ef = m_af * c + (1 - m_af) * m_ef; m_es = m_as * c + (1 - m_as) * m_es
            m_sg = m_ag * (m_ef - m_es) + (1 - m_ag) * m_sg
        n_done += 1

    last = bars[-1]
    final_flows = flows + [(last["d"], last["c"] * shares)]
    peak_in = max((r["net_in"] for r in rows), default=D("0"))
    peak_pnl, mdd = D("0"), D("0")
    for r in rows:
        peak_pnl = max(peak_pnl, r["pnl"]); mdd = max(mdd, peak_pnl - r["pnl"])
    worst = min(((r["pnl"] / r["net_in"]) for r in rows if r["net_in"] > 0), default=D("0"))
    total_pnl = rows[-1]["pnl"]
    peak_cost = max((r["cost"] for r in rows), default=D("0"))                       # 보유 원가(들고 있던 금액) 최대
    peak_shares = max((r["shares"] for r in rows), default=0)
    worst_unreal = min(((r["value"] - r["cost"]) / r["cost"] for r in rows if r["cost"] > 0), default=D("0"))   # 보유분 평가손실률 최악
    return {"rows": rows, "trades": trades, "flows": final_flows, "counts": counts, "skipped_by_cap": skipped, "realized": realized,
            "final_shares": shares, "final_avg": (cost / shares) if shares else D("0"), "final_close": last["c"],
            "total_pnl": total_pnl, "peak_invested": peak_in,
            "return_on_peak_invested": (total_pnl / peak_in) if peak_in > 0 else None,
            "xirr": xirr(final_flows), "max_drawdown_usd": mdd, "worst_return_on_invested": worst,
            "days": len(bars), "start": bars[0]["d"], "end": last["d"], "first_buy": first_buy, "days_in_market": in_market, "peak_cost": peak_cost, "peak_shares": peak_shares,
            "worst_unrealized_pct": worst_unreal,
            "skipped_by_total_cap": skipped_total}


def fmt(res):
    pct = lambda x: "-" if x is None else f"{float(x) * 100:,.2f}%"
    return {"기간": f"{res['start']} ~ {res['end']} ({res['days']}거래일)",
            "첫 매수일 / 보유한 날": f"{res.get('first_buy')} / {res.get('days_in_market')}일",
            "체결 횟수": res["counts"], "최종 보유": f"{res['final_shares']}주 (평균 {res['final_avg']:.2f}, 종가 {res['final_close']})",
            "총 손익($)": f"{float(res['total_pnl']):,.2f}", "실현손익($)": f"{float(res['realized']):,.2f}",
            "최대 순투입($)": f"{float(res['peak_invested']):,.2f}",
            "최대투입 대비 수익률": pct(res["return_on_peak_invested"]), "연환산 수익률(XIRR)": pct(res["xirr"]),
            "최대 손익 하락폭($)": f"{float(res['max_drawdown_usd']):,.2f}",
            "최악 시점 투입대비 수익률": pct(res["worst_return_on_invested"])}


def build_strategy(name, config_path, a_qty=None, b_qty=None):
    """설정 파일(strategies.<name>)의 파라미터로 전략을 만든다. 시드 포지션은 0 으로 둔다(백테스트는 처음부터 시작)."""
    cfg = json.loads(Path(config_path).expanduser().read_text())["strategies"][name]
    params = dict(cfg.get("params", {}))
    if a_qty is not None:
        params["a_qty"] = a_qty
    if b_qty is not None:
        params["b_qty"] = b_qty
    sc = {**cfg, "params": params, "initial_position": {"shares": 0, "avg_cost": "0"}}
    return load_strategy(name, sc), cfg


def main(argv=None):
    p = argparse.ArgumentParser(description="전략 일봉 백테스트 (qqqm / qld / tqqq)")
    p.add_argument("--data", required=True, help="kiwoomcli candles stock-daily --format json 결과 파일")
    p.add_argument("--strategy", default="qqqm", help="전략 id (설정 파일의 strategies 키): qqqm, qld, tqqq")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--start", default=None, help="시작일 YYYYMMDD (기본: 데이터 처음)")
    p.add_argument("--init-shares", type=int, default=None, help="시작 보유(기본: qqqm 1주, 그 외 0주=RSI 조건부터 시작)")
    p.add_argument("--haircut", default="0", help="지정가 체결 보수 옵션($): 가격에서 이만큼 더 통과해야 체결")
    p.add_argument("--fee", default="0", help="수수료율 (예: 0.0025)")
    p.add_argument("--a-qty", type=int, default=None)
    p.add_argument("--b-qty", type=int, default=None)
    p.add_argument("--cap", default=None, help="주문당 한도($, 가격 x 수량). 기본: 한도 없음")
    p.add_argument("--total-cap-krw", default=None, help="총 매입금액 한도(원). 예: 100000000")
    p.add_argument("--fx", default=None, help="원/달러 환율(총 매입한도 환산용, 기본: 전략 params.fx_krw_per_usd 또는 1400)")
    a = p.parse_args(argv)
    bars = load_bars(a.data)
    if a.start:
        s = datetime.strptime(a.start, "%Y%m%d").date()
        bars = [b for b in bars if b["d"] >= s]
    st, cfg = build_strategy(a.strategy, a.config, a.a_qty, a.b_qty)
    init = a.init_shares if a.init_shares is not None else (1 if a.strategy == "qqqm" else 0)
    cap = None if a.cap is None else D(a.cap)
    total = None
    if a.total_cap_krw:
        fx = D(a.fx or cfg.get("params", {}).get("fx_krw_per_usd") or "1400")
        total = D(a.total_cap_krw) / fx
    common = dict(init_shares=init, haircut=D(a.haircut), fee_rate=D(a.fee), max_notional=cap, max_total_cost=total)
    res = simulate(bars, st, **common)
    dca = simulate(bars, st, slots=("A",), **common)
    for name, r in ((f"전략 {a.strategy}(A+B+S)", res), ("비교: A만(매도·B 없음)", dca)):
        print(f"=== {name} ===")
        for k, v in fmt(r).items():
            print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
