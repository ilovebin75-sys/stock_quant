"""SPCX(SpaceX, NASDAQ) 개별 종목 전략 — 규칙은 QLD 전략(qld.py)과 같고 종목만 SPCX (K2 의 spcx_qld 와 같은 방식).
사이클 20거래일. A = 마감 30분 전~10분 전(조기폐장일은 자동으로 당겨짐) LOC @ 매도1호가 x 1.10, B = 2회차부터 09:45 NY 이후 지정가 @ 평단 - $1.
익절(S): 평단 x tp_multiplier(기본 1.30) 지정가에 보유의 20%(내림) 매도, 사이클당 1회. 5주 미만이면 매도 없음. 익절 체결일은 이후 매수 없음.
매수 수량: params.max_buy_usd 가 있으면 A, B 각각 '주문가격 x 수량 <= max_buy_usd' 안의 최대 주수(1주도 못 사면 주문 없음). 없으면 a_qty/b_qty 고정(기본 5주).
처음 진입 조건(MACD>시그널, RSI 50~55)은 기본으로 쓰지 않는다. 쓰려면 params.first_entry_gate = true.
전량 청산(X, params.exit_enabled 기본 켜짐): 폐장 30분 전~10분 전(조기폐장일은 앞당김) 현재가(호가 중간값)를 오늘 종가로 보고
  EMA(20) > EMA(60) 이고 현재가 < EMA(20) 이면 -> (1) 이 전략의 미체결 주문(익절 S, B, A) 전부 취소 (2) 취소 확인 후 보유의 exit_sell_ratio(기본 0.5=50%, 내림, 최소 1주) 지정가(bid x 0.97) 매도. [2026-12-09: 전량 -> 50%]
  청산 조건이 맞는 날은 A 매수도 내지 않는다. 회차(사이클)는 초기화하지 않고 그대로 이어가며, 청산 매도(X)는 '사이클당 익절 1회'에 세지 않는다.
  [2026-12-08] 청산(X)은 사이클당 1회: 이번 사이클에 이미 청산이 체결됐으면 그 뒤로는 조건이 맞아도 청산하지 않고 평소대로 A/B 매수를 이어간다(params.exit_once_per_cycle=false 로 끔)."""
from dataclasses import replace
from decimal import Decimal, ROUND_FLOOR

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from decimal import ROUND_HALF_UP
from .qld import Strategy as _Qld
from .schd import ema_series
from .ema_sell import EmaSellMixin


class _SpcxCore(_Qld):
    label = "SPCX_QLD"

    def _a_window(self, ctx):
        return self.in_entry_window(ctx)

    def _needs_rsi(self, ctx):
        return not ctx.ever_bought and self._p("first_entry_gate", False) is True

    # ---- 전량 청산 규칙 ------------------------------------------------------------------------
    def _exit_on(self):
        return self._p("exit_enabled", True) is not False

    def _exit_n(self, key, default):
        v = self._p(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or not 2 <= v <= 250:
            raise Blocked(f"{key.upper()}_INVALID")
        return v

    def _exit_qty(self, shares):
        """[2026-12-09] 청산(X) 매도 수량: 보유 x params.exit_sell_ratio(기본 0.5) 내림, 최소 1주(1주 보유면 1주 전량). 비율 1 이면 전량."""
        r = dec(self._p("exit_sell_ratio", "0.5"), "EXIT_SELL_RATIO")
        if not (Decimal("0") < r <= Decimal("1")):
            raise Blocked("EXIT_SELL_RATIO_INVALID")
        q = int((Decimal(int(shares)) * r).to_integral_value(rounding=ROUND_FLOOR))
        return max(1, min(q, int(shares)))

    def _exit_done(self, ctx):
        """[2026-12-08] 사이클당 청산 1회 (params.exit_once_per_cycle, 기본 켜짐): 이번 사이클에 오늘 이전 청산이 체결됐으면 청산 판단을 하지 않는다
        (조건이 계속 맞아도 평소처럼 A/B 매수를 이어간다. 새 사이클에서 다시 청산 가능)."""
        return self._p("exit_once_per_cycle", True) is not False and bool(getattr(ctx, "exit_done_before_today", False))

    def _exit_time(self, ctx):
        return self._exit_on() and not self._exit_done(ctx) and self.in_entry_window(ctx)

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._exit_time(ctx)

    def exit_check(self, ctx):
        """청산 조건 계산 (주문 아님). 데이터 부족이면 None."""
        tr = ctx.trend or {}
        closes = tr.get("closes")
        fast, slow = self._exit_n("exit_ema_fast", 20), self._exit_n("exit_ema_slow", 60)
        if not closes or len(closes) < slow + 1:
            return None
        if closes[-1][0] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("SPCX_TREND_INCLUDES_TODAY")
        mid = (ctx.ask + ctx.bid) / 2
        if mid <= 0:
            return None
        series = [c for _, c in closes] + [mid]
        f, sl = ema_series(series, fast)[-1], ema_series(series, slow)[-1]
        return {"ema_fast": f, "ema_slow": sl, "price": mid, "fast_n": fast, "slow_n": slow, "trigger": bool(f > sl and mid < f)}

    def _exit_triggered(self, ctx):
        if not self._exit_time(ctx):
            return None
        ex = self.exit_check(ctx)
        return ex if ex is not None and ex["trigger"] else None

    def wants_cancel_all(self, ctx):
        return "X" not in ctx.existing_slots_today and self._exit_triggered(ctx) is not None

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
        if self._exit_on() and self._exit_done(ctx) and self.in_entry_window(ctx):
            out.append({"signal": f"{self.symbol}_EXIT_DONE_THIS_CYCLE", "note": "이번 사이클에 이미 청산함 - 청산 판단 없음, A/B 매수 계속"})
        if self._exit_time(ctx) and "X" not in ctx.existing_slots_today:
            try:
                ex = self.exit_check(ctx)
            except Blocked as exc:
                return out + [{"signal": f"{self.symbol}_EXIT_BLOCKED", "reason": str(exc)}]
            if ex is None:
                return out + [{"signal": f"{self.symbol}_EXIT_DATA_UNAVAILABLE"}]
            out.append({"signal": f"{self.symbol}_EXIT_TRIGGERED" if ex["trigger"] else f"{self.symbol}_EXIT_NOT_TRIGGERED",
                        "price": f"{ex['price']:.2f}", f"ema{ex['fast_n']}": f"{ex['ema_fast']:.2f}",
                        f"ema{ex['slow_n']}": f"{ex['ema_slow']:.2f}", "action": "CANCEL_ALL_AND_SELL_PART" if ex["trigger"] else None})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if not self._exit_on():
            return base
        n1, n2 = self._p("exit_ema_fast", 20), self._p("exit_ema_slow", 60)
        return (f"{base} · [청산] 폐장 30분 전 EMA{n1}>EMA{n2} 이고 현재가<EMA{n1} 이면 미체결 전부 취소 후 보유의 {float(self._p('exit_sell_ratio', '0.5')) * 100:g}% 매도 (회차는 그대로 이어감, 사이클당 1회)")

    def plan_orders(self, ctx):
        if self._exit_time(ctx):
            ex = self.exit_check(ctx)
            if ex is not None and ex["trigger"]:
                if ctx.shares < 1 or "X" in ctx.existing_slots_today:
                    return []                                             # 보유 없음/이미 청산 주문 있음: 오늘 A 매수도 없음
                px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
                if px <= 0:
                    raise Blocked("EXIT_SELL_PRICE_NONPOSITIVE")
                qx = self._exit_qty(ctx.shares)
                return [OrderPlan("X", "SELL", qx, "LIMIT", px,
                                  f"{'전량' if qx >= ctx.shares else f'{qx}/{ctx.shares}주 (보유의 ' + str(self._p('exit_sell_ratio', '0.5')) + ')'} 청산: EMA{ex['fast_n']}>EMA{ex['slow_n']} 이고 현재가 {ex['price']:.2f} < EMA{ex['fast_n']} {ex['ema_fast']:.2f}")]
        plans = super().plan_orders(ctx)
        raw = self.params.get("max_buy_usd")
        if raw is None:
            return plans
        cap = dec(raw, "MAX_BUY_USD")
        if not (Decimal("0") < cap <= Decimal("100000")):
            raise Blocked("MAX_BUY_USD_INVALID")
        out = []
        for p in plans:
            if p.side == "BUY":
                q = int((cap / p.price).to_integral_value(rounding=ROUND_FLOOR)) if p.price > 0 else 0
                if q < 1:
                    continue
                p = replace(p, qty=q, note=f"{p.note} 한도${cap}")
            out.append(p)
        return out


class Strategy(EmaSellMixin, _SpcxCore):
    """[2026-12-11] 부분 매도 P1/P2/P3(ema_sell.py, params.ema_sell_enabled 기본 꺼짐)를 얹은 SPCX_QLD 전략. 이 클래스를 물려받는 다른 전략도 같은 스위치를 갖지만 기본 꺼짐이라 영향 없음."""
