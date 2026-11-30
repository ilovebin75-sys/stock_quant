"""전량 청산 규칙 (SPCX 와 같은 규칙, 전략에 섞어 쓰는 믹스인).

폐장 30분 전~10분 전(조기폐장일은 같이 앞당김) 현재가(호가 중간값)를 오늘 종가로 보고
  EMA(20) > EMA(60) 이고 현재가 < EMA(20) 이면
  (1) 이 전략의 미체결 주문(익절 S, B, A) 전부 취소  (2) 취소 확인 후 보유 전량 지정가(bid x 0.97) 매도 (슬롯 X).
청산 조건이 맞는 날은 A 매수도 내지 않는다. 회차(사이클)는 초기화하지 않고, 청산 매도(X)는 '사이클당 익절 1회'에 세지 않는다.
params: exit_enabled(전략별 기본값), exit_ema_fast(20), exit_ema_slow(60), exit_sell_multiplier(0.97)."""
from decimal import ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from .schd import ema_series


class EmaExitMixin:
    def _exit_default(self):
        return True

    def _exit_on(self):
        return self._p("exit_enabled", self._exit_default()) is not False

    def _exit_n(self, key, default):
        v = self._p(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or not 2 <= v <= 250:
            raise Blocked(f"{key.upper()}_INVALID")
        return v

    def _exit_time(self, ctx):
        return self._exit_on() and self.in_entry_window(ctx)

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._exit_time(ctx)

    def exit_check(self, ctx):
        tr = ctx.trend or {}
        closes = tr.get("closes")
        fast, slow = self._exit_n("exit_ema_fast", 20), self._exit_n("exit_ema_slow", 60)
        if not closes or len(closes) < slow + 1:
            return None
        if closes[-1][0] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("EXIT_TREND_INCLUDES_TODAY")
        mid = (ctx.ask + ctx.bid) / 2
        if mid <= 0:
            return None
        series = [c for _, c in closes] + [mid]
        f, sl = ema_series(series, fast)[-1], ema_series(series, slow)[-1]
        return {"ema_fast": f, "ema_slow": sl, "price": mid, "fast_n": fast, "slow_n": slow, "trigger": bool(f > sl and mid < f)}

    def wants_cancel_all(self, ctx):
        if "X" in ctx.existing_slots_today or not self._exit_time(ctx):
            return False
        ex = self.exit_check(ctx)
        return ex is not None and ex["trigger"]

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
        if self._exit_time(ctx) and "X" not in ctx.existing_slots_today:
            try:
                ex = self.exit_check(ctx)
            except Blocked as exc:
                return out + [{"signal": "EXIT_BLOCKED", "reason": str(exc)}]
            if ex is None:
                return out + [{"signal": "EXIT_DATA_UNAVAILABLE"}]
            out.append({"signal": "EXIT_TRIGGERED" if ex["trigger"] else "EXIT_NOT_TRIGGERED",
                        "price": f"{ex['price']:.2f}", f"ema{ex['fast_n']}": f"{ex['ema_fast']:.2f}",
                        f"ema{ex['slow_n']}": f"{ex['ema_slow']:.2f}",
                        "action": "CANCEL_ALL_AND_SELL_ALL" if ex["trigger"] else None})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if not self._exit_on():
            return base
        n1, n2 = self._p("exit_ema_fast", 20), self._p("exit_ema_slow", 60)
        return (f"{base} · [청산] 폐장 30분 전 EMA{n1}>EMA{n2} 이고 현재가<EMA{n1} 이면 미체결 전부 취소 후 전량 매도 (회차는 그대로 이어감)")

    def plan_orders(self, ctx):
        if self._exit_time(ctx):
            ex = self.exit_check(ctx)
            if ex is not None and ex["trigger"]:
                if ctx.shares < 1 or "X" in ctx.existing_slots_today:
                    return []                                             # 보유 없음/이미 청산 주문 있음: 오늘 A 매수도 없음
                px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
                if px <= 0:
                    raise Blocked("EXIT_SELL_PRICE_NONPOSITIVE")
                return [OrderPlan("X", "SELL", ctx.shares, "LIMIT", px,
                                  f"전량 청산: EMA{ex['fast_n']}>EMA{ex['slow_n']} 이고 현재가 {ex['price']:.2f} < EMA{ex['fast_n']} {ex['ema_fast']:.2f}")]
        return super().plan_orders(ctx)
