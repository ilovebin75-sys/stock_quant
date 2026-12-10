"""[2026-12-11 분리] 부분 매도 P1/P2/P3 공용 믹스인 (params.ema_sell_enabled, 기본 꺼짐) — bin spcx_qld 계열(spcx_qld, tqqq_qld, soxl_qld, ant_qld, spxl_qld, nvda_qld)이 같이 쓴다.
EMA20>EMA60 인 상승 구간에서 폐장 30분 전~10분 전, 오늘 시가의 위치로 한 단계만 본다.
  P1 시가>EMA5 이고 현재가<EMA5 -> 보유의 10% / P2 EMA10<시가<=EMA5 이고 현재가<EMA10 -> 20% / P3 EMA20<시가<=EMA10 이고 현재가<EMA20 -> 20%.
  각 단계는 사이클당 1회(체결 기준), 청산 X 가 걸리는 날은 X 가 우선, 매도하는 날은 A 매수 없음(미체결 S/B 는 X 와 같이 먼저 취소). EMA 기준값은 직전 거래일까지 완결 봉.
  오늘 시가를 못 받으면 P 주문 없음(P_OPEN_UNAVAILABLE). 매도가 = 매수호가 x exit_sell_multiplier(0.97), 수량 = 내림(보유 x 비율), 최소 1주.
"""
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from .schd import ema_series


class EmaSellMixin:
    SIG_PREFIX = property(lambda self: f"{self.symbol}_P")             # 신호 이름 접두어: 종목별 (예: TQQQ_P_TRIGGERED, SOXL_P_TRIGGERED)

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
            raise Blocked("EMA_SELL_TREND_INCLUDES_TODAY")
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
            return out + [{"signal": self.SIG_PREFIX + "_BLOCKED", "reason": str(exc)}]
        st = r["status"]
        if st == "OFF":
            return out
        sig = {"DATA": self.SIG_PREFIX + "_DATA_UNAVAILABLE", "OPEN_UNAVAILABLE": "P_OPEN_UNAVAILABLE", "NO_UPTREND": self.SIG_PREFIX + "_NO_UPTREND", "NO_TIER": self.SIG_PREFIX + "_NO_TIER",
               "DONE": self.SIG_PREFIX + "_DONE_THIS_CYCLE", "NOT_TRIGGERED": self.SIG_PREFIX + "_NOT_TRIGGERED", "NO_SHARES": self.SIG_PREFIX + "_NO_SHARES",
               "X_FIRST": self.SIG_PREFIX + "_SKIPPED_X_FIRST", "TRIGGERED": self.SIG_PREFIX + "_TRIGGERED"}[st]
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
        return super().plan_orders(ctx)
