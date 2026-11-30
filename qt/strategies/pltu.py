"""PLTU 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.

매수 수량은 고정: A(LOC) a_qty주(기본 1), B(지정가) b_qty주(기본 1). (예전의 예산/환율 기반 수량 계산은 쓰지 않음)
사이클(20회차, 설정 cycle_len 으로 변경 가능):
  - 1회차 = 자동매수가 처음 전송된 거래일. **맨 처음 1회차만** 전일 MACD(12,26,9) > 시그널(골든크로스 이후) 이고 RSI(14) 가 50~55 일 때 시작
    (조건 불충족 날은 주문 없음, 회차도 세지 않음)
  - 익절이 체결돼도 회차는 초기화하지 않고 20회차까지 계속 진행 (익절은 한 사이클(20회) 안에 1회만)
  - 20회차 다음 거래일 = 새 1회차 (RSI 조건 없음, 엔진이 20 거래일마다 자동 전환), 익절 기회도 새로 생김
  - 보유 수량/평균단가는 사이클이 바뀌어도 그대로 유지 (20회차 매도 없음)
매수 (하루 최대 2건):
  - 1회차: A 만.  A = 15:30~15:50 NY, LOC @ 현재가(매도1호가) x 1.10, 수량 a_qty(기본 1주)
  - 2회차~: A + B.  B = 09:45 NY 이후 지정가 @ 평균단가 - $1, 수량 b_qty(기본 1주) (보유 1주 이상일 때)
  - 익절이 체결된 날은 이후 매수(A/B)를 내지 않음 (다음 거래일부터는 같은 사이클에서 계속 매수)
매도 (S): 09:30 NY 이후 지정가 @ 평균단가 x 1.30 (= +30%), 수량 = min(보유, 내림(보유 x tp_sell_fraction)) (기본 20%, 예전 tp_fraction 설정은 무시), 내림한 수량이 1주 미만(보유 5주 미만)이면 매도 안 함, 하루 1건, 사이클당 1회(체결되면 남은 날은 매도 안 걸음)
"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy

def tp_qty(shares, fraction=Decimal("0.20")):
    """익절 수량 = 보유 x 비율 (내림). 1주 미만이면 0 -> 익절 주문을 내지 않는다 (비율 20% 면 5주 이상 보유해야 매도)."""
    return min(shares, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR)))


class Strategy(BaseStrategy):
    cycle_len = 20

    def _p(self, key, default=None):
        return self.params.get(key, default)

    # ---- 설정값 -------------------------------------------------------------------------------
    def _qty(self, key, default=1):
        v = self._p(key, default)
        if isinstance(v, bool):
            raise Blocked(f"{key.upper()}_INVALID")
        try:
            q = int(v)
        except (TypeError, ValueError):
            raise Blocked(f"{key.upper()}_INVALID")
        if str(v).strip() != str(q) or not 1 <= q <= 1000:        # 8.5, "abc", 0, 5000 같은 설정 오타 방지
            raise Blocked(f"{key.upper()}_INVALID")
        return q

    def _fraction(self):
        """익절 매도 비율. 0 < 비율 <= 1 이어야 한다 (20 같은 % 오타 방지). 예전 tp_fraction 설정은 무시한다."""
        f = dec(self._p("tp_sell_fraction", "0.20"), "TP_SELL_FRACTION")
        if not (Decimal("0") < f <= Decimal("1")):
            raise Blocked("TP_SELL_FRACTION_INVALID")
        return f

    def _a_window(self, ctx):
        t = ctx.now_ny.time()
        return hhmm(self._p("a_start_ny", "15:30")) <= t < hhmm(self._p("a_end_ny", "15:50"))

    # ---- RSI (맨 처음 진입만) -----------------------------------------------------------------
    def _needs_rsi(self, ctx):
        return not ctx.ever_bought

    def _rsi(self, ctx):
        return (ctx.trend or {}).get("rsi14")

    def _rsi_ok(self, ctx):
        r = self._rsi(ctx)
        if r is None:
            return False
        return dec(self._p("rsi_min", "50"), "RSI_MIN") <= r <= dec(self._p("rsi_max", "55"), "RSI_MAX")

    def _macd_ok(self, ctx):
        """전일 MACD > 시그널(골든크로스 이후). 데이터 없으면 None."""
        t = ctx.trend or {}
        m, sg = t.get("macd"), t.get("macd_signal")
        if m is None or sg is None:
            return None
        return m > sg

    def _entry_ok(self, ctx):
        return self._rsi_ok(ctx) and self._macd_ok(ctx) is True

    def wants_trend(self, ctx):
        return self._needs_rsi(ctx) and self._a_window(ctx) and "A" not in ctx.existing_slots_today

    # ---- 주문 계획 ----------------------------------------------------------------------------
    def plan_orders(self, ctx):
        t = ctx.now_ny.time()
        plans = []
        if ctx.shares >= 1 and ctx.filled_sells_this_cycle == 0 and t >= hhmm(self._p("s_start_ny", "09:30")):   # 사이클당 익절 1회
            price = (ctx.avg_cost * dec(self._p("tp_multiplier", "1.30"), "TP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            frac = self._fraction()
            qty = tp_qty(ctx.shares, frac)
            if qty >= 1:                                                                  # 20% 가 1주 미만(보유 5주 미만)이면 매도 없음
                plans.append(OrderPlan("S", "SELL", qty, "LIMIT", price, f"avg*1.30 보유의 {frac * 100:.0f}%"))
        if "S" in ctx.filled_slots_today:
            return plans                                              # 익절일: 이후 매수 없음
        if ctx.cycle_day >= 2 and ctx.shares >= 1 and t >= hhmm(self._p("b_start_ny", "09:45")):
            b = (ctx.avg_cost - dec(self._p("b_below_avg_usd", "1.00"), "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
            if b <= 0:
                raise Blocked("B_LIMIT_NONPOSITIVE")
            plans.append(OrderPlan("B", "BUY", self._qty("b_qty"), "LIMIT", b, "avg-1"))
        if self._a_window(ctx) and (not self._needs_rsi(ctx) or self._entry_ok(ctx)):
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            plans.append(OrderPlan("A", "BUY", self._qty("a_qty"), "LOC", a, "ask*1.10"))
        return plans

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님)."""
        out = []
        if "S" in ctx.filled_slots_today:
            out.append({"signal": "PLTU_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수 중단, 이번 사이클 익절 완료(다음 거래일부터 매수 재개)"})
        if self._needs_rsi(ctx) and self._a_window(ctx) and "A" not in ctx.existing_slots_today:
            r, mo = self._rsi(ctx), self._macd_ok(ctx)
            if r is None or mo is None:
                sig = "PLTU_FIRST_ENTRY_DATA_UNAVAILABLE"
            elif not self._rsi_ok(ctx):
                sig = "PLTU_FIRST_ENTRY_WAIT_RSI"
            elif not mo:
                sig = "PLTU_FIRST_ENTRY_WAIT_MACD"
            else:
                sig = "PLTU_FIRST_ENTRY_OK"
            out.append({"signal": sig, "rsi14": None if r is None else str(r.quantize(CENT)),
                        "macd_above_signal": mo,
                        "range": f"{self._p('rsi_min', '50')}~{self._p('rsi_max', '55')}"})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        """아침 리포트용 익절 상태 한 줄."""
        if not sell_enabled:
            return "[익절] 설정에서 매도가 꺼져 있어 익절 주문이 나가지 않습니다"
        if sold_this_cycle >= 1:
            return "[익절] 이번 사이클 익절 완료 - 남은 날은 매도 주문 없음 (다음 사이클에 다시 가능)"
        if shares < 1:
            return "[익절] 보유 없음 - 익절 주문 없음"
        frac = self._fraction()
        qty = tp_qty(shares, frac)
        if qty < 1:
            need = int((Decimal(1) / frac).to_integral_value(rounding=ROUND_CEILING))
            return f"[익절] 보유 {shares}주 - {need}주 미만이라 익절 주문 없음"
        mult = dec(self._p("tp_multiplier", "1.30"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return (f"[익절] 보유 {shares}주 - 매일 장 시작에 평균단가 x {mult} = ${price:,.2f} 지정가 {qty}주"
                f"(보유의 {frac * 100:.0f}%) 주문")

