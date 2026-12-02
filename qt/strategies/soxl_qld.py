"""SOXL(반도체 3배) 를 QLD 규칙으로 매매하는 전략 — 규칙은 tqqq_qld.py / spcx_qld.py (QLD 규칙 + 전량 청산 X)와 동일하고 종목만 SOXL,
거기에 '손절(L)' 규칙을 더한다.
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier(기본 1.30) 에 보유 20% (사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액: params.order_budget_krw(원) 안의 최대 주수 = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)), 1주도 못 사면 주문 없음.
롱숏전략 soxl_pro 와 같은 종목이라 둘 중 하나만 켠다 (켜진 것끼리 겹치면 설정 검증이 거부). 설정값은 qt_config.json 의 soxl_qld 항목.

손절(L, params.stop_loss_enabled 기본 켜짐):
  - 손절가 = 사이클의 첫 매수(1회차 매수) 체결일의 저가와 그 전 거래일 저가 중 낮은 값. 그 사이클(20회차) 동안 그대로 쓰고,
    다음 사이클의 첫 매수가 체결되면 새로 정한다 (새 사이클 첫 매수 전까지는 이전 손절가를 유지). 직전 손절 이후의 매수만 대상
  - 첫 매수 체결일 다음 거래일부터, 정규장 중 현재가(없으면 호가 중간값)가 손절가보다 낮으면
    (1) 이 전략의 미체결 주문 전부 취소 (2) 취소 확인 후 보유 전량 지정가(bid x 0.97) 매도 (슬롯 L)
  - 손절 날은 0회차: 그날 A/B/익절 주문 없음. 손절 매도가 체결되면 다음 거래일이 새 1회차 (보유 0 에서 A 부터)"""
from datetime import datetime
from decimal import ROUND_HALF_UP

from ..core.common import CENT, NY, Blocked, dec
from ..core.types import OrderPlan
from .tqqq_qld import Strategy as _Tqqq


class Strategy(_Tqqq):
    label = "SOXL_QLD"

    # ---- 손절 ----------------------------------------------------------------------------------
    def _stop_on(self):
        return self._p("stop_loss_enabled", True) is not False

    @staticmethod
    def _last_stop_day(rows):
        d = [it["trading_day"] for it in rows if it["side"] == "SELL" and it["slot"] == "L" and it["filled_qty"] > 0]
        return max(d) if d else ""

    def _buy_day(self, rows):
        """손절가 기준일 = 직전 손절 이후, 체결된 매수가 있는 가장 최근 사이클의 '첫 매수 체결일' (없으면 None).
        사이클 번호는 cycle_start 가 매 실행마다 만든 함수(self._idx)로 계산한다 (없으면 모두 같은 사이클)."""
        last = self._last_stop_day(rows)
        days = sorted({it["trading_day"] for it in rows if it["side"] == "BUY" and it["filled_qty"] > 0 and it["trading_day"] > last})
        if not days:
            return None
        idx = getattr(self, "_idx", None) or (lambda d: 0)
        first = {}
        for d in days:
            first.setdefault(idx(d), d)
        return first[max(first)]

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

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._stop_possible(ctx)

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
        return super().plan_orders(ctx)

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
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
        if not self._stop_on():
            return base
        return f"{base} · [손절] 사이클 첫 매수일 저가·전일 저가 중 낮은 값(사이클 동안 고정) 아래로 현재가가 내려가면 미체결 전부 취소 후 전량 매도, 그날은 0회차 (다음 거래일 1회차)"

    # ---- 사이클: 손절 체결 다음 거래일이 새 1회차 ---------------------------------------------------
    def cycle_start(self, default, rows, ny, sessions):
        last = self._last_stop_day(rows) if self._stop_on() else ""
        today = ny.strftime("%Y%m%d")
        if not last:
            start = default
        elif last >= today:
            start = ny.date().isoformat()                              # 손절한 날: 오늘이 곧 0회차(주문 없음), 내일이 1회차
        else:
            start = sessions.next_session(last)

        def idx(day):                                                  # 그 날짜가 속한 사이클 번호(0부터), 계산 못 하면 0
            try:
                info = sessions.info(datetime.strptime(day, "%Y%m%d").replace(hour=12, tzinfo=NY), start)
                return (info["n_sessions"] - 1) // self.cycle_len if info.get("is_session") else 0
            except Exception:
                return 0
        self._idx = idx
        return start
