"""TQQQ 를 QLD 규칙으로 매매하는 전략 — 규칙은 spcx_qld.py(QLD 규칙 + 전량 청산 X)와 같고 종목만 TQQQ (K2 의 tqqq_qld 와 같은 방식).
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20% (사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액: params.order_budget_krw(원) 가 있으면 '그 금액 안에서 살 수 있는 최대 주수' = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)),
1주도 못 사면 주문 없음(BUDGET_BELOW_ONE_SHARE 표시). 없으면 spcx_qld 와 같이 max_buy_usd(달러) 한도 또는 고정 수량.
[2026-12-10] 부분 매도 P1/P2/P3 (params.ema_sell_enabled, 기본 꺼짐): EMA20>EMA60 인 상승 구간에서 폐장 30분 전~10분 전, 오늘 시가의 위치로 한 단계만 본다.
  P1 시가>EMA5 이고 현재가<EMA5 -> 보유의 10% / P2 EMA10<시가<=EMA5 이고 현재가<EMA10 -> 20% / P3 EMA20<시가<=EMA10 이고 현재가<EMA20 -> 20%.
  각 단계는 사이클당 1회(체결 기준), 청산 X 가 걸리는 날은 X 가 우선, 매도하는 날은 A 매수 없음(미체결 S/B 는 X 와 같이 먼저 취소). EMA 기준값은 직전 거래일까지 완결 봉.
  오늘 시가를 못 받으면 P 주문 없음(P_OPEN_UNAVAILABLE). 매도가 = 매수호가 x exit_sell_multiplier(0.97), 수량 = 내림(보유 x 비율), 최소 1주.
기존 tqqq 전략(40회 사이클)·tqqq_pro(롱숏)와 같은 종목이라 켜진 것끼리 겹치면 설정 검증이 거부한다."""
from dataclasses import replace
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from .schd import ema_series
from .spcx_qld import Strategy as _Spcx


class Strategy(_Spcx):
    label = "TQQQ_QLD"

    def plan_orders(self, ctx):
        plans = super().plan_orders(ctx)
        raw = self.params.get("order_budget_krw")
        if raw in (None, ""):
            return plans
        budget = dec(raw, "ORDER_BUDGET_KRW")
        fx = dec(self._p("fx_krw_per_usd", "1400"), "FX")
        if budget <= 0 or fx <= 0:
            raise Blocked("ORDER_BUDGET_INVALID")
        out = []
        for p in plans:
            if p.side != "BUY":
                out.append(p)
                continue
            one = p.price * fx                                             # 1주 가격(원, 주문가격 기준)
            q = int((budget / one).to_integral_value(rounding=ROUND_FLOOR)) if p.price > 0 else 0
            if q < 1:
                out.append(replace(p, qty=0, note=f"BUDGET_BELOW_ONE_SHARE|one_share_krw={one:.0f}|budget_krw={budget:.0f}"))
                continue
            out.append(replace(p, qty=min(q, 1000), note=f"{p.note} 예산 {budget:.0f}원 / 1주 {one:.0f}원"))
        return out
