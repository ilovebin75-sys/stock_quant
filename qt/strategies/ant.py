"""ANT(Anthropic, NASDAQ) 전략 (순수 규칙) — NVDA/QQQM 전략과 똑같은 규칙을 ANT 에 적용한다. 종목/거래소는 설정(symbol, exchange)에서 읽고 규칙은 qqqm.py 를 그대로 쓴다.

사이클(40거래일): 1회차 = 첫 자동매수가 전송된 거래일. 40회차 다음 거래일 = 새 1회차. 보유 수량/평균단가는 사이클이 바뀌어도 유지.
매수: 1회차는 A 만, 2회차부터 A + B.
      A = 15:30 NY 이후(조기폐장일은 폐장 30분 전) LOC a_qty주 @ 매도1호가 x 1.10 / B = 지정가 b_qty주 @ 평균단가 - $1 (09:45 NY 이후, 보유 1주 이상)
      익절(S)이 체결된 날은 이후 매수 없음.
매도: S = 09:30 NY 이후 지정가 @ 평균단가 x tp_multiplier(기본 1.25), 수량 = floor(보유 x tp_sell_fraction(기본 0.20)), 하루 1건, 사이클당 1회. 5주 미만 보유면 매도 안 함.
"""
from dataclasses import replace
from decimal import Decimal, ROUND_FLOOR

from ..core.common import Blocked, dec
from .qqqm import Strategy as _Qqqm


class Strategy(_Qqqm):
    """params.max_buy_usd 가 있으면: 매수 주문(A, B) 각각을 '주문 가격 x 수량 <= max_buy_usd' 안의 최대 주수로 낸다.
    (A 는 LOC 지정가 = 매도1호가 x 1.10 기준이라 최악의 경우에도 한도를 넘지 않는다. 1주도 못 사면 그 주문은 내지 않는다.)
    max_buy_usd 가 없으면 a_qty/b_qty 고정 수량 그대로(QQQM/NVDA 와 같음)."""
    label = "ANT"

    def plan_orders(self, ctx):
        plans = super().plan_orders(ctx)
        raw = self.params.get("max_buy_usd")
        if raw is None:
            return plans
        cap = dec(raw, "MAX_BUY_USD")
        if not (Decimal("0") < cap <= Decimal("100000")):
            raise Blocked("MAX_BUY_USD_INVALID")
        out = []
        for p in plans:
            if p.side == "BUY":
                q = int((cap / p.price).to_integral_value(rounding=ROUND_FLOOR)) if p.price > 0 else 0
                if q < 1:
                    continue                                                   # 한도 안에서 1주도 못 사면 주문 없음
                p = replace(p, qty=q, note=f"{p.note} 한도${cap}")
            out.append(p)
        return out
