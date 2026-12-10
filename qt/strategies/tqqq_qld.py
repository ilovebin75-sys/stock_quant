"""TQQQ 를 QLD 규칙으로 매매하는 전략 — 규칙은 spcx_qld.py(QLD 규칙 + 전량 청산 X)와 같고 종목만 TQQQ (K2 의 tqqq_qld 와 같은 방식).
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20% (사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액: params.order_budget_krw(원) 가 있으면 '그 금액 안에서 살 수 있는 최대 주수' = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)),
1주도 못 사면 주문 없음(BUDGET_BELOW_ONE_SHARE 표시). 없으면 spcx_qld 와 같이 max_buy_usd(달러) 한도 또는 고정 수량.
[2026-12-10] 부분 매도 P1/P2/P3 (params.ema_sell_enabled, 기본 꺼짐): EMA20>EMA60 인 상승 구간에서 폐장 30분 전~10분 전, 오늘 시가의 위치로 한 단계만 본다.
  P1 시가>EMA5 이고 현재가<EMA5 -> 보유의 10% / P2 EMA10<시가<=EMA5 이고 현재가<EMA10 -> 20% / P3 EMA20<시가<=EMA10 이고 현재가<EMA20 -> 20%.
  각 단계는 사이클당 1회(체결 기준), 청산 X 가 걸리는 날은 X 가 우선, 매도하는 날은 A 매수 없음(미체결 S/B 는 X 와 같이 먼저 취소). EMA 기준값은 직전 거래일까지 완결 봉.
  오늘 시가를 못 받으면 P 주문 없음(P_OPEN_UNAVAILABLE). 매도가 = 매수호가 x exit_sell_multiplier(0.97), 수량 = 내림(보유 x 비율), 최소 1주.
기존 tqqq 전략(40회 사이클)·tqqq_pro(롱숏)와 같은 종목이라 켜진 것끼리 겹치면 설정 검증이 거부한다."""
from dataclasses import replace
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from .schd import ema_series
from .spcx_qld import Strategy as _Spcx


class Strategy(_Spcx):
    label = "TQQQ_QLD"

    # ---- [2026-12-10] 부분 매도 P1/P2/P3 ----------------------------------------------------------
    P_TIERS = (("P1", "ema_sell_p1_frac", "0.10", 5), ("P2", "ema_sell_p2_frac", "0.20", 10), ("P3", "ema_sell_p3_frac", "0.20", 20))

    def _ema_sell_on(self):
        return self._p("ema_sell_enabled", False) is True

    def _p_time(self, ctx):
        return self._ema_sell_on() and self.in_entry_window(ctx)

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._p_time(ctx)

    def _p_frac(self, key, default):
        r = dec(self._p(key, default), key.upper())
        if not (Decimal("0") < r <= Decimal("1")):
            raise Blocked(f"{key.upper()}_INVALID")
        return r

    def p_check(self, ctx):
        """P1~P3 판단 (주문 아님). dict(status=..., ...). status: OFF/DATA/OPEN_UNAVAILABLE/NO_UPTREND/NO_TIER/DONE/NOT_TRIGGERED/TRIGGERED/X_FIRST."""
        if not self._p_time(ctx):
            return {"status": "OFF"}
        tr = ctx.trend or {}
        closes = tr.get("closes")
        if not closes or len(closes) < 61:
            return {"status": "DATA"}
        if closes[-1][0] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("TQQQ_QLD_TREND_INCLUDES_TODAY")
        op = tr.get("today_open")
        if op is None or op <= 0:
            return {"status": "OPEN_UNAVAILABLE"}
        mid = (ctx.ask + ctx.bid) / 2
        if mid <= 0:
            return {"status": "DATA"}
        base = [c for _, c in closes]
        e = {n: ema_series(base, n)[-1] for n in (5, 10, 20)}                 # 직전 거래일 기준 EMA
        full = base + [mid]
        up = ema_series(full, 20)[-1] > ema_series(full, 60)[-1]               # 청산(X)과 같이 현재가를 오늘 종가로 보고 상승 구간 판단
        info = {"open": op, "price": mid, "ema5": e[5], "ema10": e[10], "ema20": e[20]}
        if not up:
            return {"status": "NO_UPTREND", **info}
        if op > e[5]:
            tier = ("P1", "ema_sell_p1_frac", "0.10", 5)
        elif op > e[10]:
            tier = ("P2", "ema_sell_p2_frac", "0.20", 10)
        elif op > e[20]:
            tier = ("P3", "ema_sell_p3_frac", "0.20", 20)
        else:
            return {"status": "NO_TIER", **info}
        slot, key, dflt, n = tier
        info.update(slot=slot, n=n, ref=e[n])
        if slot in ctx.cycle_sold_slots or slot in ctx.existing_slots_today:
            return {"status": "DONE", **info}
        if not mid < e[n]:
            return {"status": "NOT_TRIGGERED", **info}
        if ctx.shares < 1:
            return {"status": "NO_SHARES", **info}
        q = max(1, min(int((Decimal(int(ctx.shares)) * self._p_frac(key, dflt)).to_integral_value(rounding=ROUND_FLOOR)), int(ctx.shares)))
        if super()._exit_triggered(ctx) is not None:
            return {"status": "X_FIRST", **info}
        return {"status": "TRIGGERED", "qty": q, **info}

    def _p_triggered(self, ctx):
        r = self.p_check(ctx)
        return r if r["status"] == "TRIGGERED" else None

    def wants_cancel_all(self, ctx):
        if super().wants_cancel_all(ctx):
            return True
        return not any(sl in ctx.existing_slots_today for sl in ("P1", "P2", "P3")) and self._p_triggered(ctx) is not None

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
        if not self._ema_sell_on():
            return out
        try:
            r = self.p_check(ctx)
        except Blocked as exc:
            return out + [{"signal": "TQQQ_P_BLOCKED", "reason": str(exc)}]
        st = r["status"]
        if st == "OFF":
            return out
        sig = {"DATA": "TQQQ_P_DATA_UNAVAILABLE", "OPEN_UNAVAILABLE": "P_OPEN_UNAVAILABLE", "NO_UPTREND": "TQQQ_P_NO_UPTREND", "NO_TIER": "TQQQ_P_NO_TIER",
               "DONE": "TQQQ_P_DONE_THIS_CYCLE", "NOT_TRIGGERED": "TQQQ_P_NOT_TRIGGERED", "NO_SHARES": "TQQQ_P_NO_SHARES",
               "X_FIRST": "TQQQ_P_SKIPPED_X_FIRST", "TRIGGERED": "TQQQ_P_TRIGGERED"}[st]
        d = {"signal": sig}
        for k in ("slot", "open", "price", "ema5", "ema10", "ema20"):
            if k in r:
                d[k] = r[k] if isinstance(r[k], str) else (f"{r[k]:.2f}" if not isinstance(r[k], (int,)) else r[k])
        if st == "TRIGGERED":
            d["qty"] = r["qty"]
            d["action"] = "CANCEL_ALL_AND_SELL_PART"
        return out + [d]

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if not self._ema_sell_on():
            return base
        return (f"{base} · [매도1·2·3] EMA20>EMA60 상승 구간, 폐장 30분 전 오늘 시가 위치별 1단계: 시가>EMA5·현재가<EMA5 -> 10% / EMA10<시가<EMA5·현재가<EMA10 -> 20% / "
                f"EMA20<시가<EMA10·현재가<EMA20 -> 20% (각각 사이클당 1회, 청산 X 우선)")

    def plan_orders(self, ctx):
        px_ = self._p_triggered(ctx)
        if px_ is not None and "X" not in ctx.existing_slots_today and not any(sl in ctx.existing_slots_today for sl in ("P1", "P2", "P3")):
            px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if px <= 0:
                raise Blocked("P_SELL_PRICE_NONPOSITIVE")
            return [OrderPlan(px_["slot"], "SELL", px_["qty"], "LIMIT", px,
                              f"매도{px_['slot'][1]}: EMA20>EMA60 이고 시가 {px_['open']:.2f} 구간, 현재가 {px_['price']:.2f} < EMA{px_['n']} {px_['ref']:.2f} -> {px_['qty']}/{ctx.shares}주")]
        if any(sl in ctx.existing_slots_today for sl in ("P1", "P2", "P3")) and self._ema_sell_on() and self.in_entry_window(ctx):
            return []                                                     # 오늘 P 주문이 이미 나갔으면 A/B 는 내지 않는다
        plans = super().plan_orders(ctx)
        raw = self.params.get("order_budget_krw")
        if raw in (None, ""):
            return plans
        budget = dec(raw, "ORDER_BUDGET_KRW")
        fx = dec(self._p("fx_krw_per_usd", "1400"), "FX")
        if budget <= 0 or fx <= 0:
            raise Blocked("ORDER_BUDGET_INVALID")
        out = []
        for p in plans:
            if p.side != "BUY":
                out.append(p)
                continue
            one = p.price * fx                                             # 1주 가격(원, 주문가격 기준)
            q = int((budget / one).to_integral_value(rounding=ROUND_FLOOR)) if p.price > 0 else 0
            if q < 1:
                out.append(replace(p, qty=0, note=f"BUDGET_BELOW_ONE_SHARE|one_share_krw={one:.0f}|budget_krw={budget:.0f}"))
                continue
            out.append(replace(p, qty=min(q, 1000), note=f"{p.note} 예산 {budget:.0f}원 / 1주 {one:.0f}원"))
        return out
