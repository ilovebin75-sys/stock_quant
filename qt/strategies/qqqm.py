"""QQQM 전략 (순수 규칙). 브로커/DB/전송은 qt.core 가 담당한다.

사이클(40거래일): 1회차 = 첫 자동매수가 전송된 거래일. 40회차 다음 거래일 = 새 1회차. 익절이 체결돼도 회차는 초기화하지
      않고 40회차까지 계속 진행한다. 보유 수량/평균단가는 사이클이 바뀌어도 유지된다.
매수: 1회차는 A 만, 2회차부터 A + B.
      A = 15:30 NY 이후 LOC a_qty주 @ 기준가(매도1호가) x 1.10 / B = 지정가 b_qty주 @ 평균단가 - $1 (09:45 NY 이후, 보유 1주 이상일 때)
      a_qty/b_qty 는 params 로 설정(기본 1)
      하루 각 1회(슬롯 A/B 는 공통 저널이 보장). 익절(S)이 체결된 날은 이후 매수(A/B)를 내지 않는다(다음 거래일부터 같은 사이클에서 계속 매수).
매도: S = 매일 장 시작(09:30 NY)과 함께 지정가 매도 @ 평균단가 x 1.25, 하루 1건(슬롯 S). 익절은 한 사이클(40회) 안에 1회만(체결되면 그 사이클의 남은 날은 매도를 걸지 않음)
      수량 = min(보유, floor(보유 x tp_sell_fraction)), 비율은 설정 tp_sell_fraction (기본 0.20 = 보유의 20%)
      내림한 수량이 1주 미만이면(보유 5주 미만) 매도 주문을 내지 않음. 추세/EMA 계산은 쓰지 않음
      사이클 40일차 매도는 없음(홀딩). 다음 거래일부터 새 사이클 1일차로 자동 시작(보유/평균단가 유지, 익절 1회 기회도 새로 생김).
"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy
from .exit_rule import EmaExitMixin


def sell_qty(shares, fraction):
    """익절 수량 = 보유 x 비율 (내림). 1주 미만이면 0 -> 익절 주문을 내지 않는다 (비율 20% 면 5주 이상 보유해야 매도)."""
    return min(shares, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR)))


class _QqqmRules(BaseStrategy):
    def _p(self, key, default):
        return self.params.get(key, default)

    def _qty(self, key):
        q = self.params.get(key, 1)
        if type(q) is not int or not 1 <= q <= 10:
            raise Blocked(f"{key.upper()}_INVALID")                         # 수량은 1~10 정수만 (설정 오타 방지)
        return q

    def _sell_window(self, ctx):
        return ctx.now_ny.time() >= hhmm(self._p("s_start_ny", "09:30")) and ctx.shares >= 1

    def _fraction(self):
        """익절 매도 비율. 0 < 비율 <= 1 이어야 한다 (20 같은 % 오타 방지). 예전 tp_fraction 설정은 무시한다."""
        f = dec(self._p("tp_sell_fraction", "0.20"), "TP_SELL_FRACTION")
        if not (Decimal("0") < f <= Decimal("1")):
            raise Blocked("TP_SELL_FRACTION_INVALID")
        return f

    def plan_orders(self, ctx):
        t = ctx.now_ny.time()
        plans = []
        if self._sell_window(ctx) and ctx.filled_sells_this_cycle == 0:                  # 사이클당 익절 1회
            frac = self._fraction()
            qty = sell_qty(ctx.shares, frac)
            if qty >= 1:                                                                  # 20% 가 1주 미만(보유 5주 미만)이면 매도 없음
                price = (ctx.avg_cost * dec(self._p("tp_multiplier", "1.25"), "TP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
                plans.append(OrderPlan("S", "SELL", qty, "LIMIT", price, f"avg*1.25 보유의 {frac * 100:.0f}%"))
        if "S" in ctx.filled_slots_today:
            return plans                                                                  # 익절 체결일: 이후 매수 없음
        if ctx.cycle_day >= 2 and ctx.shares >= 1 and t >= hhmm(self._p("b_start_ny", "09:45")):   # 1회차는 A 만
            b = (ctx.avg_cost - dec(self._p("b_below_avg_usd", "1.00"), "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
            if b <= 0:
                raise Blocked("B_LIMIT_NONPOSITIVE")
            plans.append(OrderPlan("B", "BUY", self._qty("b_qty"), "LIMIT", b, "avg-1"))
        if self.in_entry_window(ctx):
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            plans.append(OrderPlan("A", "BUY", self._qty("a_qty"), "LOC", a, "ask*1.10"))
        return plans

    def sell_signals(self, ctx):
        if "S" in ctx.filled_slots_today:
            return [{"signal": "QQQM_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수 중단, 이번 사이클 익절 완료(다음 거래일부터 매수 재개)"}]
        return []

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        """아침 리포트용 익절 상태 한 줄."""
        if not sell_enabled:
            return "[익절] 설정에서 매도가 꺼져 있어 익절 주문이 나가지 않습니다"
        if sold_this_cycle >= 1:
            return "[익절] 이번 사이클 익절 완료 - 남은 날은 매도 주문 없음 (다음 사이클에 다시 가능)"
        if shares < 1:
            return "[익절] 보유 없음 - 익절 주문 없음"
        frac = self._fraction()
        qty = sell_qty(shares, frac)
        if qty < 1:
            need = int((Decimal(1) / frac).to_integral_value(rounding=ROUND_CEILING))
            return f"[익절] 보유 {shares}주 - {need}주 미만이라 익절 주문 없음"
        mult = dec(self._p("tp_multiplier", "1.25"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return (f"[익절] 보유 {shares}주 - 매일 장 시작에 평균단가 x {mult} = ${price:,.2f} 지정가 {qty}주"
                f"(보유의 {frac * 100:.0f}%) 주문")


class Strategy(EmaExitMixin, _QqqmRules):
    """QQQM 규칙(_QqqmRules) + 전량 청산 규칙(EmaExitMixin)."""
    def _exit_default(self):
        return self.strategy_id in ("qqqm", "nvda", "ant")   # 전량 청산 규칙 기본 켜짐 (params.exit_enabled=false 로 끔)
