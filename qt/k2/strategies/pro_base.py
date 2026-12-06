"""[quant_k2 복사본 2026-11-22, 원본 qt/strategies/tqqq_pro.py — k2 롱숏 전략 공통 기반] TQQQ/SQQQ 전환 전략 (tqqq_pro = TQQQ 쪽, sqqq_pro = SQQQ 쪽). 순수 규칙, 브로커/DB/안전검사는 qt.core 담당.

신호 (두 전략 공통, 항상 TQQQ 기준): 종가 30분 전(15:30 NY 이후)에
    EMA10 > EMA20 -> 상승(BULL)   |   EMA10 <= EMA20 -> 하락/중립(BEAR)   (기본값. 백테스트 2025~26: 5/10 은 -7%, 10/20 은 +31%)
  EMA 는 TQQQ 일봉 완결 봉 + 그 시각 현재가(호가 중간값)를 오늘 종가로 보고 계산한다.
  신호 데이터가 없거나 오래됐으면 그날은 주문 없음.
tqqq_pro (long_side=True):  BULL -> A: LOC 매수 a_qty(기본 2주).  BEAR -> X: 보유 TQQQ 전량 즉시 매도(체결 가능한 지정가)
sqqq_pro (long_side=False): BEAR -> A: LOC 매수 a_qty(기본 2주).  BULL -> X: 보유 SQQQ 전량 즉시 매도
  -> 두 전략이 같은 신호를 보므로 하루에 한쪽은 사고, 반대쪽 보유분은 판다. 신호가 유지되면 매일 2주씩 추가 매수.
익절 (S): 장중(s_start_ny 이후) 매 실행(5분)마다 매도 호가 >= 내 평균단가 x 1.12 이면 보유 전량 지정가 매도.
  미리 걸어두는 예약 매도를 쓰지 않는 이유: 걸려 있으면 15:30 전환 매도가 수량 부족으로 막히기 때문.
  익절 체결일에는 이후 매수/전환 없음.
'시장가'는 이 시스템 전송 계층이 지원하지 않아, 현재 매수호가 x flip_sell_multiplier(기본 0.97) 지정가로 낸다 (사실상 즉시 체결).
"""
from .close_window import in_close_window
from datetime import time
from decimal import ROUND_HALF_UP

from ...core.common import CENT, Blocked, dec, hhmm
from ...core.types import OrderPlan
from ...strategies.base import BaseStrategy


class ProStrategy(BaseStrategy):
    long_side = True                       # True: 상승 신호에 매수 / False: 하락 신호에 매수
    label = "TQQQ_PRO"

    def __init__(self, strategy_id, sc):
        super().__init__(strategy_id, sc)
        self.signal_symbol = str(self._p("signal_symbol", "TQQQ")).upper()
        self.signal_exchange = self._p("signal_exchange", "NASDAQ")
        self.ema_fast = self._int("ema_fast", 10, 2, 100)
        self.ema_slow = self._int("ema_slow", 20, 3, 200)
        if self.ema_fast >= self.ema_slow:
            raise Blocked("EMA_PERIODS_INVALID")

    def _p(self, key, default=None):
        return self.params.get(key, default)

    def _int(self, key, default, lo, hi):
        v = self._p(key, default)
        if isinstance(v, bool):
            raise Blocked(f"{key.upper()}_INVALID")
        try:
            q = int(v)
        except (TypeError, ValueError):
            raise Blocked(f"{key.upper()}_INVALID")
        if str(v).strip() != str(q) or not lo <= q <= hi:
            raise Blocked(f"{key.upper()}_INVALID")
        return q

    def _window(self, ctx):
        return in_close_window(ctx, self.params)   # [2026-11-26] 마감 30분 전~10분 전 (조기폐장 자동)

    def _done_today(self, ctx):
        return "S" in ctx.filled_slots_today

    def wants_trend(self, ctx):
        return (self._window(ctx) and not self._done_today(ctx)
                and "A" not in ctx.existing_slots_today and "X" not in ctx.existing_slots_today)

    def _bull(self, ctx):
        t = ctx.trend or {}
        f, s = t.get("ema_fast"), t.get("ema_slow")
        return None if f is None or s is None else f > s

    def _price_ok(self, ctx):
        """[2026-12-06] params.price_filter=true 면 매수 조건을 좁힌다 (기본 꺼짐 = 예전과 같음).
        롱: 신호 종목 현재가 > EMA빠름 > EMA느림   |   숏: 현재가 < EMA빠름 <= EMA느림.  현재가 = 신호 종목 호가 중간값(엔진이 EMA 계산에 쓴 값)."""
        if self._p("price_filter", False) is not True:
            return True
        t = ctx.trend or {}
        px, f = t.get("signal_price"), t.get("ema_fast")
        if px is None or f is None:
            return False                                              # 데이터 없으면 사지 않음
        return px > f if self.long_side else px < f

    def _buy_qty(self, ctx):
        """매수 수량. params.a_budget_krw 가 있으면 '그 금액(원) 안에서 살 수 있는 최대 주수'(매도1호가 x 환율 기준, 소수점 버림),
        없으면 고정 a_qty. 1주도 못 사면 qty 0 + BUDGET_BELOW_ONE_SHARE 표시 (엔진이 주문을 건너뛰고 아침 리포트에 알림)."""
        budget = self._p("a_budget_krw")
        if budget in (None, ""):
            return self._int("a_qty", 2, 1, 1000), "ask*1.10"
        b = dec(budget, "A_BUDGET_KRW")
        fx = dec(self._p("fx_krw_per_usd", "1400"), "FX")
        if b <= 0 or fx <= 0:
            raise Blocked("A_BUDGET_INVALID")
        one = ctx.ask * fx                                         # 1주 가격(원)
        qty = int(b // one)
        if qty < 1:
            return 0, f"BUDGET_BELOW_ONE_SHARE|one_share_krw={one:.0f}|budget_krw={b:.0f}"
        return min(qty, 1000), f"ask*1.10 budget {b:.0f}원 / 1주 {one:.0f}원"

    def plan_orders(self, ctx):
        plans = []
        t = ctx.now_ny.time()
        if ctx.shares >= 1 and t >= hhmm(self._p("s_start_ny", "09:30")) and self._p("tp_enabled", True) is not False:   # [k2] tp_enabled=false 면 익절 없음
            target = (ctx.avg_cost * dec(self._p("tp_multiplier", "1.12"), "TP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if ctx.bid >= target:
                plans.append(OrderPlan("S", "SELL", ctx.shares, "LIMIT", target, "avg*1.12 도달 전량"))
        if self._done_today(ctx) or not self._window(ctx):
            return plans
        bull = self._bull(ctx)
        if bull is None:
            return plans                                              # 신호 없음: 주문 없음
        if bull == self.long_side:                                    # 이 종목을 사야 하는 날
            if not self.long_side and not getattr(ctx, "long_started", True):
                return plans                                          # [2026-11-23] 롱으로 시작: 롱이 처음 사기 전까지 인버스 매수 없음
            if not self._price_ok(ctx):
                return plans                                          # [2026-12-06] price_filter: 현재가가 EMA 빠른선 바깥쪽이 아니면 그날 매수 없음 (전환은 그대로)
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            qty, note = self._buy_qty(ctx)
            plans.append(OrderPlan("A", "BUY", qty, "LOC", a, note))
        elif ctx.shares >= 1:                                         # 반대 신호: 보유분 전량 정리
            px = (ctx.bid * dec(self._p("flip_sell_multiplier", "0.97"), "FLIP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if px <= 0:
                raise Blocked("FLIP_SELL_PRICE_NONPOSITIVE")
            plans.append(OrderPlan("X", "SELL", ctx.shares, "LIMIT", px, "신호 전환 전량 매도(bid*0.97)"))
        return plans

    def sell_signals(self, ctx):
        out = []
        if self._done_today(ctx):
            out.append({"signal": self.label + "_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수/전환 없음"})
        if self._window(ctx) and "A" not in ctx.existing_slots_today and "X" not in ctx.existing_slots_today:
            t = ctx.trend or {}
            bull = self._bull(ctx)
            name = self.label + ("_SIGNAL_DATA_UNAVAILABLE" if bull is None else "_SIGNAL_BULL" if bull else "_SIGNAL_BEAR")
            if bull is False and not self.long_side and not getattr(ctx, "long_started", True):
                name = self.label + "_WAIT_LONG_FIRST"                  # 하락 신호지만 롱이 아직 시작 전이라 인버스 매수 대기
            if bull is not None and bull == self.long_side and self._p("price_filter", False) is True and not self._price_ok(ctx):
                name = self.label + "_PRICE_FILTER_NO_BUY"            # 신호 방향은 맞지만 현재가가 EMA 빠른선 안쪽이라 오늘 매수 없음
            out.append({"signal": name, "ema_fast": None if bull is None else str(t["ema_fast"].quantize(CENT)),
                        "ema_slow": None if bull is None else str(t["ema_slow"].quantize(CENT)),
                        "action": None if bull is None else ("BUY" if bull == self.long_side else "SELL_ALL")})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        if not sell_enabled:
            return "[매도] 설정에서 매도가 꺼져 있어 익절/전환 매도 주문이 나가지 않습니다"
        if shares < 1:
            return "[매도] 보유 없음"
        if self._p("tp_enabled", True) is False:
            return f"[매도] 보유 {shares}주 - 익절 없음, 종가 30분 전 반대 신호면 전량 매도"
        mult = dec(self._p("tp_multiplier", "1.12"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return (f"[매도] 보유 {shares}주 - 매도호가가 평균단가 x {mult} = ${price:,.2f} 이상이면 전량 익절, "
                f"종가 30분 전 반대 신호면 전량 매도")


