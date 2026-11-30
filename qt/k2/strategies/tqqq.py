"""[quant_k2 복사본 2026-11-21, 원본 qt/strategies/tqqq.py] TQQQ 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.

사이클(40회차):
  - 1회차 = 자동매수가 처음 전송된 거래일. **맨 처음 1회차**는 직전 종가 기준
      MACD(12,26,9) 가 시그널 선 위(골든크로스 이후)  AND  RSI(14) 가 50~60  일 때만 시작
    (조건 불충족 날은 주문 없음, 회차도 세지 않음)
  - 익절(S) 체결일의 다음 거래일 = 새 1회차 (조건 없음)
  - 40회차 다음 거래일 = 새 1회차. 이때만 추세에 따라 시작 조건을 본다 (params.rollover_gate, 기본 켜짐)
      상승추세(EMA20 > EMA60) 이면 조건 없이 시작
      하락추세이면 MACD 골든크로스 이후 AND RSI 50~60 이 될 때까지 신규 매수(A)를 보류 (보유분의 익절 주문은 그대로 걸림)
      조건이 충족돼 A 가 전송된 날이 새 1회차
  - 보유 수량/평균단가는 사이클이 바뀌어도 그대로 유지 (40회차 매도 없음)
매수 수량 [k2 2026-11-21 변경]: 설정 params.order_budget_krw 가 있으면 첫 매수/A/B 각각
  수량 = 내림(order_budget_krw / (주문가격 x fx_krw_per_usd))  (주문가격 = A: 매도1호가x1.15 LOC 한도, B: 평단-$1 지정가)
  -> 한 건이 예산(예: 25만원)을 넘지 않는 최대 주수. 1주도 못 사면 그 주문은 내지 않음.
  order_budget_krw 가 없으면 아래의 고정 수량(first_qty/a_qty/b_qty)을 쓴다.
매수 (하루 최대 2건):
  - 1회차: A 만.  A = 15:30~15:50 NY, LOC @ 현재가(매도1호가) x 1.15, 수량 first_qty(기본 8주)
  - 2회차~: A + B.  A = LOC 수량 a_qty(기본 8주), B = 09:45 NY 이후 지정가 @ 평균단가 - $1, 수량 b_qty(기본 8주)
  - 40회차에도 A, B 매수와 매도(S)는 평소와 같고, 40회차 다음 거래일이 새 1회차
  - 익절이 체결된 날은 이후 매수(A/B)를 내지 않음 -> 다음 거래일 1회차부터 매수
매도 (S): 09:30 NY 이후 지정가 @ 평균단가 x 1.12 (= +12%), 수량 = 보유 전량, 하루 1건, 매일 걸어 둠
총 매입금액 한도(max_total_invested_krw)는 설정값이며 공통 안전검사가 적용한다 (평가금액은 한도와 무관).
"""
from .close_window import in_close_window
from datetime import datetime
from decimal import ROUND_HALF_UP

from ...core.common import CENT, NY, Blocked, dec, hhmm
from ...core.types import OrderPlan
from ...strategies.base import BaseStrategy


class Strategy(BaseStrategy):
    cycle_len = 40
    tp_resets_cycle = True

    def _p(self, key, default=None):
        return self.params.get(key, default)

    def _qty(self, key, default):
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

    def _order_qty(self, key, default, price):
        """주문 1건 수량. order_budget_krw 설정 시 예산 내 최대 주수(내림), 아니면 고정 수량."""
        if self._p("order_budget_krw") is None:
            return self._qty(key, default)
        from decimal import Decimal, ROUND_FLOOR
        budget = dec(self._p("order_budget_krw"), "ORDER_BUDGET_KRW")
        fx = dec(self._p("fx_krw_per_usd", "1400"), "FX_KRW_PER_USD")
        if not (Decimal("10000") <= budget <= Decimal("100000000")):
            raise Blocked("ORDER_BUDGET_KRW_INVALID")                 # 1만원~1억원 (단위 오타 방지)
        if not (Decimal("500") <= fx <= Decimal("3000")):
            raise Blocked("FX_KRW_PER_USD_INVALID")
        if price <= 0:
            raise Blocked("ORDER_PRICE_NONPOSITIVE")
        return min(int((budget / (price * fx)).to_integral_value(rounding=ROUND_FLOOR)), 1000)

    def budget_status(self, snap):
        """아침 리포트 한 줄: A 주문가(매도1호가 x a_ref_multiplier) 기준 25만원 예산으로 살 수 있는 주수."""
        if self._p("order_budget_krw") is None or snap.ask is None or snap.ask <= 0:
            return None
        a = (snap.ask * dec(self._p("a_ref_multiplier", "1.15"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
        n = self._order_qty("a_qty", 8, a)
        b = dec(self._p("order_budget_krw"), "ORDER_BUDGET_KRW")
        if n < 1:
            return f"[예산 부족] {self.symbol} A 주문가 ${a} -> 1건 예산 ₩{b:,.0f} 로 1주도 못 삼: A/B 매수 건너뜀"
        return f"[예산] {self.symbol} 1건 예산 ₩{b:,.0f}: A 주문가 ${a} -> {n}주"

    def _a_window(self, ctx):
        return in_close_window(ctx, self.params)   # [2026-11-26] 마감 30분 전~10분 전 (조기폐장 자동)

    # ---- 사이클 -------------------------------------------------------------------------------
    _SENT = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")      # 브로커로 전송이 시도된 상태 (엔진 SENT_STATES 와 같음)
    _rollover_wait = False                                              # cycle_start 가 매 실행마다 갱신: 40회 만료 후 조건 대기 중인지

    def _rollover_gate_on(self):
        return self._p("rollover_gate", True) is not False

    def cycle_start(self, default, rows, ny, sessions):
        """사이클 1회차 날짜(YYYY-MM-DD).
        1) 마지막 익절 체결일(오늘 제외)의 다음 거래일 (익절 이력이 없으면 엔진 기본값 = 첫 자동매수 전송일)
        2) 그 사이클이 40 거래일을 넘겼으면(40회 만료) 새 사이클은 '조건을 만족해 A 가 전송된 날'부터 시작한다.
           아직 전송된 A 가 없으면 오늘이 곧 1회차(조건 대기, self._rollover_wait=True)."""
        self._rollover_wait = False
        today, base = ny.strftime("%Y%m%d"), default.replace("-", "")
        tp_days = [it["trading_day"] for it in rows
                   if it["side"] == "SELL" and it["slot"] == "S" and it["filled_qty"] > 0
                   and base <= it["trading_day"] < today]
        cur = sessions.next_session(max(tp_days)) if tp_days else default
        if not self._rollover_gate_on():
            return cur
        for _ in range(60):                                              # 무한 루프 방지
            n = sessions.info(ny, cur)
            if not n.get("is_session") or n["n_sessions"] <= self.cycle_len:
                return cur                                               # 아직 같은 사이클 (또는 휴장일)
            c = cur.replace("-", "")
            later = []
            for it in rows:
                if it["side"] != "BUY" or it["slot"] != "A" or it["state"] not in self._SENT or it["trading_day"] <= c:
                    continue
                day = datetime.strptime(it["trading_day"], "%Y%m%d").replace(hour=12, tzinfo=NY)
                di = sessions.info(day, cur)
                if di.get("is_session") and di["n_sessions"] > self.cycle_len:
                    later.append(it["trading_day"])
            if not later:                                                # 40회 만료 후 아직 A 전송 없음 -> 오늘이 1회차, 조건 대기
                self._rollover_wait = True
                return ny.date().isoformat()
            d = min(later)
            cur = f"{d[:4]}-{d[4:6]}-{d[6:]}"                            # 새 사이클은 첫 A 가 전송된 날부터
        return cur

    # ---- 진입 조건 (첫 진입 / 40회 만료 후) --------------------------------------------------
    def _gate_kind(self, ctx):
        """None: 조건 없음, 'FIRST': 맨 처음 진입, 'ROLLOVER': 40회 만료 후 새 사이클 대기 중."""
        if not ctx.ever_bought:
            return "FIRST" if self._p("first_entry_gate", True) is not False else None   # [k2 2026-11-23] false 면 첫 진입 조건 없음
        if self._rollover_wait and ctx.cycle_day == 1 and self._rollover_gate_on():
            return "ROLLOVER"
        return None

    def _rsi(self, ctx):
        return (ctx.trend or {}).get("rsi14")

    def _rsi_ok(self, ctx):
        r = self._rsi(ctx)
        if r is None:
            return False
        return dec(self._p("rsi_min", "50"), "RSI_MIN") <= r <= dec(self._p("rsi_max", "60"), "RSI_MAX")

    def _macd_ok(self, ctx):
        """직전 종가 기준 MACD > 시그널 (골든크로스 이후). 데이터가 없으면 None."""
        t = ctx.trend or {}
        m, sg = t.get("macd"), t.get("macd_signal")
        return None if m is None or sg is None else m > sg

    def _uptrend(self, ctx):
        t = ctx.trend or {}
        a, b = t.get("ema20"), t.get("ema60")
        return None if a is None or b is None else a > b

    def _entry_ok(self, ctx):
        kind = self._gate_kind(ctx)
        if kind is None:
            return True
        if kind == "ROLLOVER" and self._uptrend(ctx) is True:
            return True                                                  # 상승추세: 조건 없이 시작
        return self._rsi_ok(ctx) and self._macd_ok(ctx) is True

    def wants_trend(self, ctx):
        return self._gate_kind(ctx) is not None and self._a_window(ctx) and "A" not in ctx.existing_slots_today

    # ---- 주문 계획 ----------------------------------------------------------------------------
    def plan_orders(self, ctx):
        t = ctx.now_ny.time()
        plans = []
        if ctx.shares >= 1 and t >= hhmm(self._p("s_start_ny", "09:30")):
            mult = dec(self._p("tp_multiplier", "1.12"), "TP_MULT")
            price = (ctx.avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
            plans.append(OrderPlan("S", "SELL", ctx.shares, "LIMIT", price, f"avg*{mult} 전량"))
        if "S" in ctx.filled_slots_today:
            return plans                                              # 익절일: 이후 매수 없음 (내일 1회차)
        if ctx.cycle_day >= 2 and ctx.shares >= 1 and t >= hhmm(self._p("b_start_ny", "09:45")):
            b = (ctx.avg_cost - dec(self._p("b_below_avg_usd", "1.00"), "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
            if b <= 0:
                raise Blocked("B_LIMIT_NONPOSITIVE")
            qb = self._order_qty("b_qty", 8, b)
            if qb >= 1:                                               # 예산으로 1주도 못 사면 B 없음
                plans.append(OrderPlan("B", "BUY", qb, "LIMIT", b, "avg-1"))
        if self._a_window(ctx) and self._entry_ok(ctx):
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.15"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            qty = self._order_qty("first_qty", 8, a) if ctx.cycle_day == 1 else self._order_qty("a_qty", 8, a)
            if qty >= 1:                                              # 예산으로 1주도 못 사면 A 없음
                plans.append(OrderPlan("A", "BUY", qty, "LOC", a, f"ask*{self._p('a_ref_multiplier', '1.15')}"))
        return plans

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님)."""
        out = []
        if "S" in ctx.filled_slots_today:
            out.append({"signal": "TQQQ_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수 중단, 다음 거래일 1회차"})
        kind = self._gate_kind(ctx)
        if kind and self._a_window(ctx) and "A" not in ctx.existing_slots_today:
            r, mk, up = self._rsi(ctx), self._macd_ok(ctx), self._uptrend(ctx)
            pre = "TQQQ_FIRST_ENTRY_" if kind == "FIRST" else "TQQQ_NEW_CYCLE_"
            if kind == "ROLLOVER" and up is True:
                name = pre + "UPTREND_OK"
            elif r is None or mk is None:
                name = pre + "DATA_UNAVAILABLE"
            elif self._entry_ok(ctx):
                name = pre + "OK"
            else:
                name = pre + ("WAIT_RSI" if not self._rsi_ok(ctx) else "WAIT_MACD")
            t = ctx.trend or {}
            out.append({"signal": name, "rsi14": None if r is None else str(r.quantize(CENT)),
                        "macd_above_signal": mk, "uptrend_ema20_gt_ema60": up,
                        "range": f"{self._p('rsi_min', '50')}~{self._p('rsi_max', '60')}"})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        """아침 리포트용 익절 상태 한 줄 (TQQQ 는 전량 매도, 사이클당 횟수 제한 없음)."""
        if not sell_enabled:
            return "[익절] 설정에서 매도가 꺼져 있어 익절 주문이 나가지 않습니다"
        if shares < 1:
            return "[익절] 보유 없음 - 익절 주문 없음"
        mult = dec(self._p("tp_multiplier", "1.12"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return f"[익절] 보유 {shares}주 - 매일 장 시작에 평균단가 x {mult} = ${price:,.2f} 지정가 전량({shares}주) 주문"

