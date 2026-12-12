"""[k2 2026-12-12, bin qt/strategies/soxl_qld.py 와 같은 규칙] SOXL(반도체 3배) 를 K2 QLD 규칙으로 매매하는 전략 — 규칙은 k2 qld.py (QLD 규칙 + 전량 청산 X + 부분 매도 P1/P2/P3)와 동일하고 종목만 SOXL,
거기에 '손절(L)' 규칙을 더한다.
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier(기본 1.30) 에 보유 20% (사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액: params.order_budget_krw(원) 안의 최대 주수 = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)), 1주도 못 사면 주문 없음.
롱숏전략 soxl_pro 와 같은 종목이라 둘 중 하나만 켠다 (켜진 것끼리 겹치면 설정 검증이 거부). 설정값은 qt_config_k2.json 의 soxl_qld 항목.

1회차 진입 조건 (params.first_entry_macd_gate, 기본 켜짐):
  - 새 사이클의 1회차 매수(A)는 직전 종가 기준 MACD(12,26,9) > 시그널(골든크로스 이후)일 때만 낸다. 데드크로스가 되면 다시 골든크로스가 될 때까지
    1회차 매수를 멈춘다 (RSI 조건은 없음). 1회차 = 처음 시작할 때, 20회차 만료 다음, 손절 다음 -> 조건이 맞아 A 가 전송된 날이 1회차.
    조건이 안 맞는 동안은 회차를 세지 않고(오늘이 계속 대기 중인 1회차), 보유분의 익절 주문은 그대로 걸린다.
  - 사이클 진행 중(2회차~20회차)의 A/B 매수는 MACD 와 무관하게 평소처럼 낸다.

손절(L, params.stop_loss_enabled 기본 켜짐):
  - 손절가 = 사이클의 첫 매수(1회차 매수) 체결일의 저가와 그 전 거래일 저가 중 낮은 값. 그 사이클(20회차) 동안 그대로 쓰고,
    다음 사이클의 첫 매수가 체결되면 새로 정한다 (새 사이클 첫 매수 전까지는 이전 손절가를 유지). 직전 손절 이후의 매수만 대상
  - 첫 매수 체결일 다음 거래일부터, 정규장 중 현재가(없으면 호가 중간값)가 손절가보다 낮으면
    (1) 이 전략의 미체결 주문 전부 취소 (2) 취소 확인 후 보유 전량 지정가(bid x 0.97) 매도 (슬롯 L)
  - 손절 날은 0회차: 그날 A/B/익절 주문 없음. 손절 매도가 체결되면 다음 거래일부터 새 1회차를 시작한다 (MACD 골든크로스일 때 A 부터)"""
from datetime import datetime
from decimal import ROUND_HALF_UP

from ...core.common import CENT, NY, Blocked, dec
from ...core.types import OrderPlan
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "SOXL_QLD"

    def _needs_rsi(self, ctx):
        """bin 과 같이 맨 처음 진입 RSI/MACD 조건은 기본으로 쓰지 않는다 (params.first_entry_gate = true 일 때만). 1회차 MACD 조건은 first_entry_macd_gate 가 따로 맡는다."""
        return not ctx.ever_bought and self._p("first_entry_gate", False) is True

    # ---- 손절 ----------------------------------------------------------------------------------
    def _stop_on(self):
        return self._p("stop_loss_enabled", True) is not False

    @staticmethod
    def _last_stop_day(rows):
        d = [it["trading_day"] for it in rows if it["side"] == "SELL" and it["slot"] == "L" and it["filled_qty"] > 0]
        return max(d) if d else ""

    def _buy_day(self, rows):
        """손절가 기준일 = 직전 손절 이후, 가장 최근 사이클 시작일(self._starts) 이후의 첫 체결 매수일.
        그 사이클에 아직 체결된 매수가 없으면(1회차 대기 중 등) 이전 사이클의 첫 체결 매수일을 그대로 쓴다. 없으면 None."""
        last = self._last_stop_day(rows)
        days = sorted({it["trading_day"] for it in rows if it["side"] == "BUY" and it["filled_qty"] > 0 and it["trading_day"] > last})
        if not days:
            return None
        for st in reversed(getattr(self, "_starts", None) or [""]):
            b = [d for d in days if d >= st.replace("-", "")]
            if b:
                return b[0]
        return days[0]

    def _stop_possible(self, ctx):
        """조회(일봉) 없이 판단: 손절을 볼 필요가 있는 상태인가."""
        if not self._stop_on() or ctx.shares < 1 or "L" in ctx.existing_slots_today:
            return False
        bd = self._buy_day(ctx.history_rows)
        return bd is not None and bd < ctx.now_ny.strftime("%Y%m%d")

    def stop_price(self, ctx):
        """손절가 = min(최근 매수 체결일 저가, 그 전 거래일 저가). 일봉 저가가 부족하면 None."""
        bd = self._buy_day(ctx.history_rows)
        lows = (ctx.trend or {}).get("lows") or {}
        if bd is None or bd not in lows:
            return None
        prev = [d for d in lows if d < bd]
        if not prev:
            return None
        return min(lows[bd], lows[max(prev)])

    def stop_check(self, ctx):
        if not self._stop_possible(ctx):
            return None
        sp = self.stop_price(ctx)
        if sp is None:
            return None
        px = ctx.last_price if ctx.last_price and ctx.last_price > 0 else (ctx.ask + ctx.bid) / 2
        if px <= 0:
            return None
        return {"stop": sp, "price": px, "trigger": bool(px < sp), "buy_day": self._buy_day(ctx.history_rows)}

    # ---- 1회차 진입 조건 (MACD 골든크로스) ------------------------------------------------------------
    def _gate_on(self):
        return self._p("first_entry_macd_gate", True) is not False

    def _gate_time(self, ctx):
        """오늘 새 사이클 1회차의 A 를 낼지 판단하는 시각인가 (대기 중인 1회차 포함)."""
        return self._gate_on() and ctx.cycle_day == 1 and self._a_window(ctx) and "A" not in ctx.existing_slots_today

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._stop_possible(ctx) or self._gate_time(ctx)

    def wants_cancel_all(self, ctx):
        if "L" in ctx.existing_slots_today:
            return False
        sc = self.stop_check(ctx)
        return bool(sc and sc["trigger"]) or super().wants_cancel_all(ctx)

    def plan_orders(self, ctx):
        if "L" in ctx.existing_slots_today:
            return []                                                   # 손절 날은 0회차: 오늘은 매수/익절/청산 주문 없음
        sc = self.stop_check(ctx)
        if sc and sc["trigger"]:
            if ctx.shares < 1:
                return []
            px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if px <= 0:
                raise Blocked("STOP_SELL_PRICE_NONPOSITIVE")
            return [OrderPlan("L", "SELL", ctx.shares, "LIMIT", px,
                              f"손절: 현재가 {sc['price']:.2f} < 손절가 {sc['stop']:.2f} (매수일 {sc['buy_day']} 저가·전일 저가 중 낮은 값)")]
        plans = super().plan_orders(ctx)
        if self._gate_time(ctx) and self._macd_ok(ctx) is not True:
            plans = [p for p in plans if p.slot != "A"]                # 1회차 A: MACD 골든크로스일 때만
        return plans

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
        if self._gate_time(ctx):
            t = ctx.trend or {}
            m, sg = t.get("macd"), t.get("macd_signal")
            if m is None or sg is None:
                out.append({"signal": "SOXL_ENTRY_DATA_UNAVAILABLE"})
            else:
                out.append({"signal": "SOXL_ENTRY_MACD_OK" if m > sg else "SOXL_ENTRY_WAIT_MACD",
                            "macd": f"{m:.4f}", "macd_signal": f"{sg:.4f}"})
        if self._stop_possible(ctx):
            sc = self.stop_check(ctx)
            if sc is None:
                out.append({"signal": "SOXL_STOP_DATA_UNAVAILABLE"})
            else:
                out.append({"signal": "SOXL_STOP_TRIGGERED" if sc["trigger"] else "SOXL_STOP_NOT_TRIGGERED",
                            "price": f"{sc['price']:.2f}", "stop": f"{sc['stop']:.2f}", "buy_day": sc["buy_day"],
                            "action": "CANCEL_ALL_AND_SELL_ALL" if sc["trigger"] else None})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if self._gate_on():
            base = f"{base} · [1회차 진입] MACD 골든크로스 구간에서만 1회차 A 매수, 데드크로스면 다음 골든크로스까지 1회차 매수 보류"
        if not self._stop_on():
            return base
        return f"{base} · [손절] 사이클 첫 매수일 저가·전일 저가 중 낮은 값(사이클 동안 고정) 아래로 현재가가 내려가면 미체결 전부 취소 후 전량 매도, 그날은 0회차 (다음 거래일 1회차)"

    # ---- 사이클: 시작일 = 조건이 맞아 1회차 A 가 전송된 날 --------------------------------------------------
    _SENT = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")      # 브로커로 전송이 시도된 상태 (엔진 SENT_STATES 와 같음)
    _rollover_wait = False                                              # cycle_start 가 매 실행마다 갱신: 새 사이클 1회차 조건 대기 중인지

    def cycle_start(self, default, rows, ny, sessions):
        """사이클 1회차 날짜(YYYY-MM-DD).
        1) 처음: 엔진 기본값 (첫 자동매수 전송일, 없으면 오늘)
        2) 손절한 날: 오늘(0회차, 주문 없음). 그 다음부터: 손절 이후 처음 전송된 A 의 날, 아직 없으면 오늘 (조건 대기 중인 1회차)
        3) 20회차를 넘긴 사이클: 만료 후 처음 전송된 A 의 날이 새 1회차, 아직 없으면 오늘 (조건 대기)
        조건 대기 중에는 회차를 세지 않는다. self._starts = 지금까지 사이클 시작일 목록 (손절가 기준 계산용)."""
        self._rollover_wait = False
        today, today_iso = ny.strftime("%Y%m%d"), ny.date().isoformat()
        last = self._last_stop_day(rows) if self._stop_on() else ""
        a_days = sorted({it["trading_day"] for it in rows if it["side"] == "BUY" and it["slot"] == "A" and it["state"] in self._SENT})
        iso = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
        if last and last >= today:
            self._starts = [today_iso]                                  # 손절한 날: 0회차
            return today_iso
        cur = default
        if last:
            nxt = sessions.next_session(last).replace("-", "")
            later = [d for d in a_days if d >= nxt]
            cur = iso(later[0]) if later else today_iso               # 손절 후 아직 A 가 없으면 오늘이 (대기 중) 1회차
        starts = [cur]
        if self._gate_on():
            for _ in range(60):                                         # 무한 루프 방지
                n = sessions.info(ny, cur)
                if not n.get("is_session") or n["n_sessions"] <= self.cycle_len:
                    break                                               # 아직 같은 사이클 (또는 휴장일)
                c = cur.replace("-", "")
                later = []
                for d in a_days:
                    if d <= c:
                        continue
                    di = sessions.info(datetime.strptime(d, "%Y%m%d").replace(hour=12, tzinfo=NY), cur)
                    if di.get("is_session") and di["n_sessions"] > self.cycle_len:
                        later.append(d)
                if not later:                                           # 만료 후 아직 A 전송 없음 -> 오늘이 1회차, 조건 대기
                    self._rollover_wait = True
                    cur = today_iso
                    starts.append(cur)
                    break
                cur = iso(min(later))                                   # 새 사이클은 첫 A 가 전송된 날부터
                starts.append(cur)
        self._starts = starts
        return cur
