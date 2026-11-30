"""TQQQ/SQQQ 전환 전략 (tqqq_pro = TQQQ 쪽, sqqq_pro = SQQQ 쪽). 순수 규칙, 브로커/DB/안전검사는 qt.core 담당.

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
from datetime import date, time
from decimal import ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy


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
        # 롱 우선 시작: long_first=true 이고 long_first_from(뉴욕 기준 YYYYMMDD) 이후 EMA 강세가 한 번도 없었으면 신호를 강세로 본다
        # (처음 강세가 나온 뒤부터는 원래 신호). 재시작할 때마다 long_first_from 을 그 날짜로 바꾼다.
        self.long_first_from = None
        if self._p("long_first", False) is True:
            raw = str(self._p("long_first_from", "")).strip()
            try:
                self.long_first_from = date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])) if len(raw) == 8 and raw.isdigit() else None
            except ValueError:
                self.long_first_from = None
            if self.long_first_from is None:
                raise Blocked("LONG_FIRST_FROM_INVALID")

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
        return self.in_entry_window(ctx)

    def _done_today(self, ctx):
        return "S" in ctx.filled_slots_today

    def wants_trend(self, ctx):
        return (self._window(ctx) and not self._done_today(ctx)
                and "A" not in ctx.existing_slots_today and "X" not in ctx.existing_slots_today)

    def _bull(self, ctx):
        t = ctx.trend or {}
        f, s = t.get("ema_fast"), t.get("ema_slow")
        if f is None or s is None:
            return None
        if self.long_first_from is not None and t.get("bull_seen_since") is False:
            return True                                               # 롱 우선 시작: 아직 강세가 한 번도 없었으면 롱 고정
        return f > s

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
        if ctx.shares >= 1 and t >= hhmm(self._p("s_start_ny", "09:30")):
            target = (ctx.avg_cost * dec(self._p("tp_multiplier", "1.12"), "TP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if ctx.bid >= target:
                plans.append(OrderPlan("S", "SELL", ctx.shares, "LIMIT", target, "avg*1.12 도달 전량"))
        if self._done_today(ctx) or not self._window(ctx):
            return plans
        bull = self._bull(ctx)
        if bull is None:
            return plans                                              # 신호 없음: 주문 없음
        if bull == self.long_side:                                    # 이 종목을 사야 하는 날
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
            forced = self.long_first_from is not None and t.get("bull_seen_since") is False
            if forced:
                name += "_LONG_FIRST"
            out.append({"signal": name, "ema_fast": None if bull is None else str(t["ema_fast"].quantize(CENT)),
                        "ema_slow": None if bull is None else str(t["ema_slow"].quantize(CENT)),
                        "action": None if bull is None else ("BUY" if bull == self.long_side else "SELL_ALL")})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        if not sell_enabled:
            return "[매도] 설정에서 매도가 꺼져 있어 익절/전환 매도 주문이 나가지 않습니다"
        if shares < 1:
            return "[매도] 보유 없음"
        mult = dec(self._p("tp_multiplier", "1.12"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return (f"[매도] 보유 {shares}주 - 매도호가가 평균단가 x {mult} = ${price:,.2f} 이상이면 전량 익절, "
                f"종가 30분 전 반대 신호면 전량 매도")


class Strategy(ProStrategy):
    long_side = True
    label = "TQQQ_PRO"
