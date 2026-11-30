"""TSLL 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.
(QLD 전략에서 출발했지만 이 파일은 QLD 와 독립이라 TSLL 만의 변경이 QLD 에 영향을 주지 않는다.)

매수 수량은 고정: A(LOC) a_qty주, B(지정가) b_qty주.
회차 규칙 (엔진의 '거래일 수' 대신 이 전략이 저널로 직접 센다):
  - 회차는 'A 또는 B 중 하나라도 체결된 거래일'만 센다. A, B 둘 다 체결되지 않은 날은 회차가 늘지 않는다.
  - 사이클은 20회차(설정 cycle_len). 20회차를 채운 다음 날이 새 1회차이고 익절 기회도 새로 생긴다(새 사이클 1회차 A 는 조건 없이 낸다).
  - **첫 진입(이번 구간에 프로그램으로 체결된 매수가 없을 때, 편입한 보유분은 무관)**: 맨 처음에는 전일 MACD(12,26,9) > 시그널 이고 RSI(14) 가 50~55 일 때만 A 를 낸다.
    손절 후 재시작할 때도 똑같이 MACD > 시그널 이고 RSI 50~55 일 때만 낸다.
    조건 불충족 날은 주문이 없고 회차도 세지 않는다.
  - **B 는 전일 종가가 200일 단순이동평균 위일 때만** 낸다(아래이거나 200일 데이터가 없으면 A 만). 설정 b_ma_filter(기본 true).
  - **그 밖의 모든 매수(A, B)는 전일 MACD > 시그널 일 때만** 낸다 (RSI 조건은 없음). MACD 데이터가 없으면 매수하지 않는다. 익절·손절 매도에는 이 조건이 없다.
손절 (L): 15:30~15:50 NY 에 현재가가 평균단가 x 0.75 이하(= -25%)이면 보유 전량을 즉시체결용 지정가(매수호가 x 0.97)로 매도한다.
  - 손절 주문이 나가는 날은 A/B/익절을 내지 않는다.
  - 손절이 체결되면 그 거래일로 회차를 0 으로 되돌린다. 다음 거래일부터 다시 첫 진입 조건(MACD > 시그널 이고 RSI 50~55)을 보고 1회차를 시작하며
    그 구간에서도 A 또는 B 가 체결돼야 1회차가 완성된다. 익절 횟수도 새로 센다.
매수 (하루 최대 2건):
  - 1회차: A 만.  A = 15:30~15:50 NY, LOC @ 현재가(매도1호가) x 1.10, 수량 a_qty
  - 2회차~: A + B.  B = 09:45 NY 이후 지정가 @ 평균단가 - $1, 수량 b_qty (보유 1주 이상일 때)
  - 익절이 체결된 날은 이후 매수(A/B)를 내지 않음
익절 (S): 09:30 NY 이후 지정가 @ 평균단가 x 1.30, 수량 = min(보유, 내림(보유 x tp_sell_fraction)) (기본 20%),
  내림한 수량이 1주 미만(보유 5주 미만)이면 매도 안 함, 하루 1건, 사이클당 1회
"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy

BUY_SLOTS = ("A", "B")


def tp_qty(shares, fraction=Decimal("0.20")):
    """익절 수량 = 보유 x 비율 (내림). 1주 미만이면 0 -> 익절 주문을 내지 않는다 (비율 20% 면 5주 이상 보유해야 매도)."""
    return min(shares, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR)))


class Strategy(BaseStrategy):
    cycle_len = 20
    trend_pages = 10                       # 200일 이동평균용 일봉을 충분히 받기 위해 (기본 5페이지)
    _last_tp_done = None            # 리포트용: report_cycle_text 가 계산한 '이번 사이클 익절 횟수'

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

    def _fraction(self):
        """익절 매도 비율. 0 < 비율 <= 1 이어야 한다 (20 같은 % 오타 방지). 예전 tp_fraction 설정은 무시한다."""
        f = dec(self._p("tp_sell_fraction", "0.20"), "TP_SELL_FRACTION")
        if not (Decimal("0") < f <= Decimal("1")):
            raise Blocked("TP_SELL_FRACTION_INVALID")
        return f

    def _unit(self, key, default):
        """0 < 배율 < 1 이어야 하는 손절 설정 (0.75 를 75 로 잘못 쓰는 오타 방지)."""
        v = dec(self._p(key, default), key.upper())
        if not (Decimal("0") < v < Decimal("1")):
            raise Blocked(f"{key.upper()}_INVALID")
        return v

    def _stop_on(self):
        v = self._p("stop_loss_enabled", False)
        if isinstance(v, str):
            return v.strip().lower() not in ("false", "0", "no", "off")
        return bool(v)

    def _a_window(self, ctx):
        t = ctx.now_ny.time()
        return hhmm(self._p("a_start_ny", "15:30")) <= t < hhmm(self._p("a_end_ny", "15:50"))

    # ---- 저널로 센 회차 (엔진의 거래일 수 회차는 쓰지 않는다) ---------------------------------
    @staticmethod
    def _day(ctx):
        return ctx.now_ny.strftime("%Y%m%d")

    def _epoch(self, ctx, today):
        """마지막 손절 체결일(오늘 이전) 다음 날부터의 저널 행. 손절 이력이 없으면 전부. 반환: (행들, 기준일)."""
        rows = ctx.history_rows or []
        stops = [r["trading_day"] for r in rows
                 if r["side"] == "SELL" and r["slot"] == "L" and (r["filled_qty"] or 0) > 0 and r["trading_day"] < today]
        base = max(stops) if stops else ""
        return [r for r in rows if r["trading_day"] > base], base

    def _fill_days(self, ctx, today):
        """A 또는 B 가 체결된 거래일(오늘 제외, 오름차순). 한 날의 회차는 이 목록에 들어가야 완성된다."""
        epoch, _ = self._epoch(ctx, today)
        return sorted({r["trading_day"] for r in epoch
                       if r["side"] == "BUY" and r["slot"] in BUY_SLOTS and (r["filled_qty"] or 0) > 0 and r["trading_day"] < today})

    def cycle_state(self, ctx, include_today=False):
        """(오늘 회차, 사이클 번호, 이번 사이클 익절 횟수, 완료 회차 수). include_today=True 는 장 마감 후 리포트용."""
        today = self._day(ctx)
        days = self._fill_days(ctx, today)
        if include_today:
            epoch, _ = self._epoch(ctx, today)
            if any(r["side"] == "BUY" and r["slot"] in BUY_SLOTS and (r["filled_qty"] or 0) > 0 and r["trading_day"] == today for r in epoch):
                days = sorted(set(days) | {today})
        n = len(days)
        k = n // self.cycle_len
        epoch, base = self._epoch(ctx, today)
        boundary = days[k * self.cycle_len - 1] if k > 0 else base
        tp = sum(1 for r in epoch if r["side"] == "SELL" and r["slot"] == "S" and (r["filled_qty"] or 0) > 0 and r["trading_day"] > boundary)
        return n % self.cycle_len + 1, k + 1, tp, n

    # ---- 첫 진입 조건 (맨 처음, 그리고 손절 후 재시작) ----------------------------------------
    def _needs_entry(self, ctx):
        """이번 구간(마지막 손절 이후)에 프로그램으로 체결된 매수가 없으면 첫 진입 조건을 본다.
        앱에서 직접 산 보유분을 장부에 편입(transfer_in)해 둔 경우에도 프로그램의 첫 매수는 이 조건을 본다."""
        epoch, _ = self._epoch(ctx, self._day(ctx))
        return not any(r["side"] == "BUY" and (r["filled_qty"] or 0) > 0 for r in epoch)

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

    def _ma_ok(self, ctx):
        """전일 종가 > 200일 단순이동평균. B 매수 필터(b_ma_filter). 200일 데이터가 없으면 None."""
        t = ctx.trend or {}
        pc, ma = t.get("previous_close"), t.get("sma200")
        if pc is None or ma is None:
            return None
        return pc > ma

    def _b_ma_filter_on(self):
        v = self._p("b_ma_filter", True)
        if isinstance(v, str):
            return v.strip().lower() not in ("false", "0", "no", "off")
        return bool(v)

    def _after_stop(self, ctx):
        """손절 이후 재시작 구간인지 (맨 처음 진입과 구분)."""
        return bool(self._epoch(ctx, self._day(ctx))[1])

    def _entry_ok(self, ctx):
        """맨 처음 진입과 손절 후 재시작 모두: MACD > 시그널 + RSI 범위."""
        return self._macd_ok(ctx) is True and self._rsi_ok(ctx)

    def wants_trend(self, ctx):
        """MACD 확인이 필요한 매수 시간대(B 시작 이후)에 A 또는 B 가 아직 안 나갔으면 추세 데이터를 요청한다."""
        if "L" in ctx.existing_slots_today or "L" in ctx.filled_slots_today:
            return False
        if ctx.now_ny.time() < hhmm(self._p("b_start_ny", "09:45")):
            return False
        return not {"A", "B"} <= set(ctx.existing_slots_today)

    # ---- 손절 ----------------------------------------------------------------------------------
    def _stop_plan(self, ctx):
        if not self._stop_on() or not self._a_window(ctx) or ctx.shares < 1 or ctx.avg_cost <= 0:
            return None
        px = ctx.last_price if ctx.last_price is not None else ctx.bid
        if px is None or px <= 0:
            return None
        trigger = (ctx.avg_cost * self._unit("stop_loss_multiplier", "0.75")).quantize(CENT, rounding=ROUND_HALF_UP)
        if px > trigger:
            return None
        limit = (ctx.bid * self._unit("stop_limit_multiplier", "0.97")).quantize(CENT, rounding=ROUND_HALF_UP)
        if limit <= 0:
            limit = CENT
        return OrderPlan("L", "SELL", ctx.shares, "LIMIT", limit, f"손절 전량 (현재가 {px} <= 평균단가x0.75 {trigger})")

    # ---- 주문 계획 ----------------------------------------------------------------------------
    def plan_orders(self, ctx):
        if "L" in ctx.existing_slots_today or "L" in ctx.filled_slots_today:
            return []                                                         # 손절 주문이 나간 날: 다른 주문 없음
        stop = self._stop_plan(ctx)
        if stop:
            return [stop]
        t = ctx.now_ny.time()
        cycle_day, cycle_no, tp_done, _ = self.cycle_state(ctx)
        rollover = cycle_no >= 2 and cycle_day == 1                              # 20회 만료 후 새 사이클 1회차: MACD 조건 없음
        plans = []
        if ctx.shares >= 1 and tp_done == 0 and t >= hhmm(self._p("s_start_ny", "09:30")):   # 사이클당 익절 1회
            price = (ctx.avg_cost * dec(self._p("tp_multiplier", "1.30"), "TP_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            frac = self._fraction()
            qty = tp_qty(ctx.shares, frac)
            if qty >= 1:                                                                  # 20% 가 1주 미만(보유 5주 미만)이면 매도 없음
                plans.append(OrderPlan("S", "SELL", qty, "LIMIT", price, f"avg*1.30 보유의 {frac * 100:.0f}%"))
        if "S" in ctx.filled_slots_today:
            return plans                                              # 익절일: 이후 매수 없음
        macd_ok = self._macd_ok(ctx) is True                                   # 모든 매수: MACD > 시그널 일 때만
        ma_ok = (not self._b_ma_filter_on()) or self._ma_ok(ctx) is True         # B 는 전일 종가가 200일선 위일 때만 (아래/데이터 없음이면 A 만)
        if macd_ok and ma_ok and cycle_day >= 2 and ctx.shares >= 1 and t >= hhmm(self._p("b_start_ny", "09:45")):
            b = (ctx.avg_cost - dec(self._p("b_below_avg_usd", "1.00"), "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
            if b <= 0:
                raise Blocked("B_LIMIT_NONPOSITIVE")
            plans.append(OrderPlan("B", "BUY", self._qty("b_qty"), "LIMIT", b, "avg-1"))
        if self._a_window(ctx) and (self._entry_ok(ctx) if self._needs_entry(ctx) else (macd_ok or rollover)):
            a = (ctx.ask * dec(self._p("a_ref_multiplier", "1.10"), "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            plans.append(OrderPlan("A", "BUY", self._qty("a_qty"), "LOC", a, "ask*1.10"))
        return plans

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님)."""
        out = []
        if "L" in ctx.existing_slots_today or "L" in ctx.filled_slots_today:
            out.append({"signal": "TSLL_STOP_LOSS_TODAY", "note": "오늘 손절 주문이 나가 매수 중단 (체결되면 회차 0, 다음 거래일부터 첫 진입 조건 확인)"})
        if "S" in ctx.filled_slots_today:
            out.append({"signal": "TSLL_TAKE_PROFIT_FILLED_TODAY", "note": "오늘 매수 중단, 이번 사이클 익절 완료(다음 거래일부터 매수 재개)"})
        cd, cno, _, _ = self.cycle_state(ctx)
        if not self._needs_entry(ctx) and not (cno >= 2 and cd == 1) and ctx.now_ny.time() >= hhmm(self._p("b_start_ny", "09:45")) \
                and not {"A", "B"} <= set(ctx.existing_slots_today):
            mo = self._macd_ok(ctx)
            if mo is None:
                out.append({"signal": "TSLL_BUY_MACD_DATA_UNAVAILABLE", "note": "MACD 데이터가 없어 A/B 매수 보류"})
            elif not mo:
                out.append({"signal": "TSLL_BUY_WAIT_MACD", "note": "MACD 가 시그널 아래라 A/B 매수 보류"})
            if self._b_ma_filter_on() and cd >= 2 and self._ma_ok(ctx) is not True and "B" not in ctx.existing_slots_today:
                out.append({"signal": "TSLL_B_BELOW_MA200" if self._ma_ok(ctx) is False else "TSLL_B_MA200_DATA_UNAVAILABLE",
                            "note": "전일 종가가 200일선 아래(또는 200일 데이터 없음)라 B 매수 없음, A 만"})
        if self._needs_entry(ctx) and self._a_window(ctx) and "A" not in ctx.existing_slots_today:
            r, mo = self._rsi(ctx), self._macd_ok(ctx)
            if mo is None or r is None:
                sig = "TSLL_FIRST_ENTRY_DATA_UNAVAILABLE"
            elif not self._rsi_ok(ctx):
                sig = "TSLL_FIRST_ENTRY_WAIT_RSI"
            elif not mo:
                sig = "TSLL_FIRST_ENTRY_WAIT_MACD"
            else:
                sig = "TSLL_FIRST_ENTRY_OK"
            out.append({"signal": sig, "rsi14": None if r is None else str(r.quantize(CENT)),
                        "macd_above_signal": mo,
                        "range": f"{self._p('rsi_min', '50')}~{self._p('rsi_max', '55')}"})
        t = ctx.trend
        if t:                                                            # 추세 데이터가 조회된 실행에서만 (200일선 필터 점검용)
            ma, pc = t.get("sma200"), t.get("previous_close")
            out.append({"signal": "TSLL_TREND_DATA", "daily_bars": t.get("bars"),
                        "previous_close": None if pc is None else str(pc),
                        "sma200": None if ma is None else str(ma.quantize(CENT)),
                        "above_ma200": None if (ma is None or pc is None) else bool(pc > ma)})
        return out

    # ---- 리포트 ---------------------------------------------------------------------------------
    def report_cycle_text(self, trend, rows, now_ny):
        """아침 리포트의 [회차] 줄: 엔진의 거래일 수 대신 'A 또는 B 가 체결된 날' 기준 회차."""
        from types import SimpleNamespace
        ctx = SimpleNamespace(now_ny=now_ny, history_rows=rows, shares=1)
        try:
            day, no, tp, done = self.cycle_state(ctx, include_today=True)
        except Exception as exc:
            return f"[회차] 계산 실패: {type(exc).__name__}"
        self._last_tp_done = tp
        _, base = self._epoch(ctx, self._day(ctx))
        since = f" (마지막 손절 {base[:4]}-{base[4:6]}-{base[6:]} 이후)" if base else ""
        if done == 0:
            return f"[회차] 0 - 체결된 매수 없음, 첫 진입 대기{since} (A 또는 B 가 체결돼야 1회차)"
        return f"[회차] 사이클 {no} · {done % self.cycle_len} 회차 완료 ({done % self.cycle_len}/{self.cycle_len}, A 또는 B 체결일 기준){since}"

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        """아침 리포트용 익절/손절 상태 한 줄."""
        if self._last_tp_done is not None:
            sold_this_cycle = self._last_tp_done          # 엔진의 거래일 수 기준 값 대신 이 전략의 회차 기준 값
        stop = ""
        if self._stop_on() and shares >= 1 and avg_cost > 0:
            trig = (avg_cost * self._unit("stop_loss_multiplier", "0.75")).quantize(CENT, rounding=ROUND_HALF_UP)
            stop = f" / [손절] 장 마감 전 현재가 ${trig:,.2f} 이하이면 전량 매도"
        if not sell_enabled:
            return "[익절] 설정에서 매도가 꺼져 있어 익절·손절 주문이 나가지 않습니다"
        if sold_this_cycle >= 1:
            return "[익절] 이번 사이클 익절 완료 - 남은 날은 매도 주문 없음 (다음 사이클에 다시 가능)" + stop
        if shares < 1:
            return "[익절] 보유 없음 - 익절 주문 없음"
        frac = self._fraction()
        qty = tp_qty(shares, frac)
        if qty < 1:
            need = int((Decimal(1) / frac).to_integral_value(rounding=ROUND_CEILING))
            return f"[익절] 보유 {shares}주 - {need}주 미만이라 익절 주문 없음" + stop
        mult = dec(self._p("tp_multiplier", "1.30"), "TP_MULT")
        price = (avg_cost * mult).quantize(CENT, rounding=ROUND_HALF_UP)
        return (f"[익절] 보유 {shares}주 - 매일 장 시작에 평균단가 x {mult} = ${price:,.2f} 지정가 {qty}주"
                f"(보유의 {frac * 100:.0f}%) 주문" + stop)
