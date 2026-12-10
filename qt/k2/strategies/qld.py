"""[quant_k2 복사본 2026-11-21, 원본 qt/strategies/qld.py] QLD 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.

매수 수량 [k2 2026-11-21 변경]: 설정 params.order_budget_krw 가 있으면 A, B 각각
  수량 = 내림(order_budget_krw / (주문가격 x fx_krw_per_usd))  (주문가격 = A: 매도1호가x1.10 LOC 한도, B: 평단-$1 지정가)
  -> 한 건이 예산(예: 25만원)을 넘지 않는 최대 주수. 1주도 못 사면 그 주문은 내지 않음.
  order_budget_krw 가 없으면 예전처럼 고정 수량 A a_qty주, B b_qty주(기본 5).
사이클(20회차, 설정 cycle_len 으로 변경 가능):
  - 1회차 = 자동매수가 처음 전송된 거래일. **맨 처음 1회차만** 전일 MACD(12,26,9) > 시그널(골든크로스 이후) 이고 RSI(14) 가 50~55 일 때 시작
    (조건 불충족 날은 주문 없음, 회차도 세지 않음)
  - 익절이 체결돼도 회차는 초기화하지 않고 20회차까지 계속 진행 (익절은 한 사이클(20회) 안에 1회만)
  - 20회차 다음 거래일 = 새 1회차 (RSI 조건 없음, 엔진이 20 거래일마다 자동 전환), 익절 기회도 새로 생김
  - 보유 수량/평균단가는 사이클이 바뀌어도 그대로 유지 (20회차 매도 없음)
매수 (하루 최대 2건):
  - 1회차: A 만.  A = 15:30~15:50 NY, LOC @ 현재가(매도1호가) x 1.10, 수량 a_qty(기본 5주)
  - 2회차~: A + B.  B = 09:45 NY 이후 지정가 @ 평균단가 - $1, 수량 b_qty(기본 5주) (보유 1주 이상일 때)
  - 익절이 체결된 날은 이후 매수(A/B)를 내지 않음 (다음 거래일부터는 같은 사이클에서 계속 매수)
매도 (S): 09:30 NY 이후 지정가 @ 평균단가 x 1.30 (= +30%), 수량 = min(보유, 내림(보유 x tp_sell_fraction)) (기본 20%, 예전 tp_fraction 설정은 무시), 내림한 수량이 1주 미만(보유 5주 미만)이면 매도 안 함, 하루 1건, 사이클당 1회(체결되면 남은 날은 매도 안 걸음)
전량 청산 (X) [k2 2026-11-28, bin spcx_qld 와 같은 규칙, params.exit_enabled 기본 켜짐]:
  폐장 25분 전~10분 전(exit_before_close_min / exit_end_before_close_min, 조기폐장 자동) 현재가(호가 중간값)를 오늘 종가로 보고
  EMA(20) > EMA(60) 이고 현재가 < EMA(20) 이면 -> (1) 이 전략이 낸 미체결 주문(S, B, A) 전부 취소 (2) 보유의 exit_sell_ratio(기본 0.5=50%, 내림, 최소 1주) 지정가(bid x 0.97) 매도. [2026-12-09: 전량 -> 50%]
  청산한 날은 그 뒤 매수/익절 주문을 내지 않는다. 회차는 초기화하지 않고, 청산 매도(X)는 '사이클당 익절 1회'에 세지 않는다.
  [2026-12-08] 청산(X)은 사이클당 1회: 이번 사이클에 이미 청산이 체결됐으면 그 뒤로는 조건이 맞아도 청산하지 않고 평소대로 A/B 매수를 이어간다(params.exit_once_per_cycle=false 로 끔).
"""
from .close_window import in_close_window
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from ...core.common import CENT, Blocked, dec, hhmm
from ...core.types import OrderPlan
from ...strategies.base import BaseStrategy
from ...strategies.schd import ema_series
from .ema_sell import EmaSellMixin

def tp_qty(shares, fraction=Decimal("0.20")):
    """익절 수량 = 보유 x 비율 (내림). 1주 미만이면 0 -> 익절 주문을 내지 않는다 (비율 20% 면 5주 이상 보유해야 매도)."""
    return min(shares, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR)))


class _QldCore(BaseStrategy):
    cycle_len = 20

    def _p(self, key, default=None):
        return self.params.get(key, default)

    # ---- 설정값 -------------------------------------------------------------------------------
    def _qty(self, key, default=5):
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

    def _order_qty(self, key, price):
        """주문 1건 수량. order_budget_krw 설정 시 예산 내 최대 주수(내림), 아니면 고정 수량."""
        if self._p("order_budget_krw") is None:
            return self._qty(key)
        budget = dec(self._p("order_budget_krw"), "ORDER_BUDGET_KRW")
        fx = dec(self._p("fx_krw_per_usd", "1400"), "FX_KRW_PER_USD")
        if not (Decimal("10000") <= budget <= Decimal("100000000")):
            raise Blocked("ORDER_BUDGET_KRW_INVALID")                 # 1만원~1억원 (단위 오타 방지)
        if not (Decimal("500") <= fx <= Decimal("3000")):
            raise Blocked("FX_KRW_PER_USD_INVALID")
        if price <= 0:
            raise Blocked("ORDER_PRICE_NONPOSITIVE")
        q = int((budget / (price * fx)).to_integral_value(rounding=ROUND_FLOOR))
        return min(q, 1000)

    def budget_status(self, snap):
        """아침 리포트 한 줄: A 주문가(매도1호가 x a_ref_multiplier) 기준 25만원 예산으로 살 수 있는 주수."""
        if self._p("order_budget_krw") is None or snap.ask is None or snap.ask <= 0:
            return None
        a = (snap.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
        n = self._order_qty("a_qty", a)
        b = dec(self._p("order_budget_krw"), "ORDER_BUDGET_KRW")
        if n < 1:
            return f"[예산 부족] {self.symbol} A 주문가 ${a} -> 1건 예산 ₩{b:,.0f} 로 1주도 못 삼: A/B 매수 건너뜀"
        return f"[예산] {self.symbol} 1건 예산 ₩{b:,.0f}: A 주문가 ${a} -> {n}주"

    def _fraction(self):
        """익절 매도 비율. 0 < 비율 <= 1 이어야 한다 (20 같은 % 오타 방지). 예전 tp_fraction 설정은 무시한다."""
        f = dec(self._p("tp_sell_fraction", "0.20"), "TP_SELL_FRACTION")
        if not (Decimal("0") < f <= Decimal("1")):
            raise Blocked("TP_SELL_FRACTION_INVALID")
        return f

    def _a_window(self, ctx):
        return in_close_window(ctx, self.params)   # [2026-11-26] 마감 30분 전~10분 전 (조기폐장 자동)

    # ---- RSI (맨 처음 진입만) -----------------------------------------------------------------
    def _needs_rsi(self, ctx):
        """맨 처음 진입 조건(MACD>시그널, RSI 범위). 설정 params.first_entry_gate=false 면 조건 없이 첫날부터 A 매수 [k2 2026-11-23]."""
        return not ctx.ever_bought and self._p("first_entry_gate", True) is not False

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
        return (self._needs_rsi(ctx) and self._a_window(ctx) and "A" not in ctx.existing_slots_today) or (ctx.shares >= 1 and self._exit_time(ctx))

    # ---- 전량 청산 규칙 (X) [2026-11-28] --------------------------------------------------------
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
        """[2026-12-08] 사이클당 청산 1회 (params.exit_once_per_cycle, 기본 켜짐): 이번 사이클에 오늘 이전 청산이 체결됐으면 청산 판단을 하지 않는다."""
        return self._p("exit_once_per_cycle", True) is not False and bool(getattr(ctx, "exit_done_before_today", False))

    def _exit_window(self, ctx):
        w = {"a_before_close_min": self._p("exit_before_close_min", 25),
             "a_end_before_close_min": self._p("exit_end_before_close_min", 10),
             "a_start_ny": self._p("exit_start_ny", "15:35"), "a_end_ny": self._p("exit_end_ny", "15:50")}
        return in_close_window(ctx, w)

    def _exit_time(self, ctx):
        """폐장 exit_before_close_min(기본 25)분 전 ~ exit_end_before_close_min(기본 10)분 전."""
        if not self._exit_on() or self._exit_done(ctx):
            return False
        w = {"a_before_close_min": self._p("exit_before_close_min", 25),
             "a_end_before_close_min": self._p("exit_end_before_close_min", 10),
             "a_start_ny": self._p("exit_start_ny", "15:35"), "a_end_ny": self._p("exit_end_ny", "15:50")}
        return in_close_window(ctx, w)

    def exit_check(self, ctx):
        """청산 조건 계산 (주문 아님). 데이터 부족이면 None."""
        closes = (ctx.trend or {}).get("closes")
        fast, slow = self._exit_n("exit_ema_fast", 20), self._exit_n("exit_ema_slow", 60)
        if not closes or len(closes) < slow + 1:
            return None
        if closes[-1][0] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("EXIT_TREND_INCLUDES_TODAY")
        if ctx.ask is None or ctx.bid is None:
            return None
        mid = (ctx.ask + ctx.bid) / 2
        if mid <= 0:
            return None
        series = [c for _, c in closes] + [mid]
        f, sl = ema_series(series, fast)[-1], ema_series(series, slow)[-1]
        return {"ema_fast": f, "ema_slow": sl, "price": mid, "fast_n": fast, "slow_n": slow,
                "trigger": bool(f > sl and mid < f)}

    def _exit_triggered(self, ctx):
        if not self._exit_time(ctx):
            return None
        ex = self.exit_check(ctx)
        return ex if ex is not None and ex["trigger"] else None

    def wants_cancel_all(self, ctx):
        """엔진 훅: True 면 이 전략의 미체결 주문을 모두 취소한 뒤 다시 계획한다."""
        return ctx.shares >= 1 and "X" not in ctx.existing_slots_today and self._exit_triggered(ctx) is not None

    # ---- 주문 계획 ----------------------------------------------------------------------------
    def plan_orders(self, ctx):
        if "X" in ctx.existing_slots_today:
            return []                                                     # 오늘 전량 청산함: 이후 주문 없음
        if ctx.shares >= 1 and self._exit_time(ctx):                      # 보유 없으면 청산 검사 없음(평소대로 A 매수)
            ex = self.exit_check(ctx)
            if ex is not None and ex["trigger"]:
                px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
                if px <= 0:
                    raise Blocked("EXIT_SELL_PRICE_NONPOSITIVE")
                qx = self._exit_qty(ctx.shares)
                return [OrderPlan("X", "SELL", qx, "LIMIT", px,
                                  f"{'전량' if qx >= ctx.shares else f'{qx}/{ctx.shares}주 (보유의 ' + str(self._p('exit_sell_ratio', '0.5')) + ')'} 청산: EMA{ex['fast_n']}>EMA{ex['slow_n']} 이고 현재가 {ex['price']:.2f} < EMA{ex['fast_n']} {ex['ema_fast']:.2f}")]
        t = ctx.now_ny.time()
        plans = []
        if ctx.shares >= 1 and ctx.filled_sells_this_cycle == 0 and t >= hhmm(self._p("s_start_ny", "09:30")):   # 사이클당 익절 1회
            mult = dec(self._p("tp_multiplier", "1.30"), "TP_MULT")
            price = (ctx.avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
            frac = self._fraction()
            qty = tp_qty(ctx.shares, frac)
            if qty >= 1:                                                                  # 20% 가 1주 미만(보유 5주 미만)이면 매도 없음
                plans.append(OrderPlan("S", "SELL", qty, "LIMIT", price, f"avg*{mult} 보유의 {frac * 100:.0f}%"))
        if "S" in ctx.filled_slots_today:
            return plans                                              # 익절일: 이후 매수 없음
        if ctx.cycle_day >= 2 and ctx.shares >= 1 and t >= hhmm(self._p("b_start_ny", "09:45")):
            b = (ctx.avg_cost - dec(self._p("b_below_avg_usd", "1.00"), "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
            if b <= 0:
                raise Blocked("B_LIMIT_NONPOSITIVE")
            qb = self._order_qty("b_qty", b)
            if qb >= 1:                                               # 예산으로 1주도 못 사면 B 없음
                plans.append(OrderPlan("B", "BUY", qb, "LIMIT", b, "avg-1"))
        if self._a_window(ctx) and (not self._needs_rsi(ctx) or self._entry_ok(ctx)):
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            note = "ask*1.10"
            s_px = [p.price for p in plans if p.slot == "S"]
            if s_px and a >= min(s_px):                               # [2026-12-01] 자전거래 방지: 매수 한도가 내 익절 매도가 이상이면 키움이 거절
                a = min(s_px) - CENT                                  # 익절가 - 1센트로 낮춤 (종가가 익절가 이상이면 익절이 먼저 체결되므로 잃는 것 없음)
                note = f"ask*1.10 -> 익절가 {min(s_px)} 아래로 낮춤(자전거래 방지)"
            qa = self._order_qty("a_qty", a)
            if qa >= 1:                                               # 예산으로 1주도 못 사면 A 없음
                plans.append(OrderPlan("A", "BUY", qa, "LOC", a, note))
        return plans

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님)."""
        out = []
        if self._exit_on() and self._exit_done(ctx) and self._exit_window(ctx):
            out.append({"signal": "EXIT_DONE_THIS_CYCLE", "note": "이번 사이클에 이미 청산함 - 청산 판단 없음, A/B 매수 계속"})
        if ctx.shares >= 1 and self._exit_time(ctx) and "X" not in ctx.existing_slots_today:
            try:
                ex = self.exit_check(ctx)
            except Blocked as exc:
                ex = None
                out.append({"signal": "EXIT_BLOCKED", "reason": str(exc)})
            else:
                if ex is None:
                    out.append({"signal": "EXIT_DATA_UNAVAILABLE"})
                else:
                    out.append({"signal": "EXIT_TRIGGERED" if ex["trigger"] else "EXIT_NOT_TRIGGERED",
                                "price": f"{ex['price']:.2f}", f"ema{ex['fast_n']}": f"{ex['ema_fast']:.2f}",
                                f"ema{ex['slow_n']}": f"{ex['ema_slow']:.2f}",
                                "action": "CANCEL_ALL_AND_SELL_PART" if ex["trigger"] else None})
        if "S" in ctx.filled_slots_today:
            out.append({"signal": "QLD_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수 중단, 이번 사이클 익절 완료(다음 거래일부터 매수 재개)"})
        if self._needs_rsi(ctx) and self._a_window(ctx) and "A" not in ctx.existing_slots_today:
            r, mo = self._rsi(ctx), self._macd_ok(ctx)
            if r is None or mo is None:
                sig = "QLD_FIRST_ENTRY_DATA_UNAVAILABLE"
            elif not self._rsi_ok(ctx):
                sig = "QLD_FIRST_ENTRY_WAIT_RSI"
            elif not mo:
                sig = "QLD_FIRST_ENTRY_WAIT_MACD"
            else:
                sig = "QLD_FIRST_ENTRY_OK"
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
        line = (f"[익절] 보유 {shares}주 - 매일 장 시작에 평균단가 x {mult} = ${price:,.2f} 지정가 {qty}주"
                f"(보유의 {frac * 100:.0f}%) 주문")
        return line + self._exit_line()

    def _exit_line(self):
        if not self._exit_on():
            return ""
        n1, n2 = self._p("exit_ema_fast", 20), self._p("exit_ema_slow", 60)
        m = self._p("exit_before_close_min", 25)
        return f"\n[청산] 폐장 {m}분 전 EMA{n1}>EMA{n2} 이고 현재가<EMA{n1} 이면 미체결 전부 취소 후 보유의 {float(self._p('exit_sell_ratio', '0.5')) * 100:g}% 매도 (회차는 그대로 이어감, 사이클당 1회)"


class Strategy(EmaSellMixin, _QldCore):
    """[2026-12-11] 부분 매도 P1/P2/P3(ema_sell.py, params.ema_sell_enabled 기본 꺼짐)를 얹은 QLD 전략. 이 클래스를 물려받는 다른 k2 전략도 같은 스위치를 갖지만 기본 꺼짐이라 영향 없음."""
