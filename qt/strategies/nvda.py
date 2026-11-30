"""NVDA 전략 (순수 규칙) — QQQM 전략과 똑같은 규칙을 NVDA 에 적용한다. 종목/거래소는 설정(symbol, exchange)에서 읽고 규칙은 qqqm.py 를 그대로 쓴다.

사이클(40거래일): 1회차 = 첫 자동매수가 전송된 거래일. 40회차 다음 거래일 = 새 1회차. 보유 수량/평균단가는 사이클이 바뀌어도 유지.
매수: 1회차는 A 만, 2회차부터 A + B.
      A = 15:30 NY 이후(조기폐장일은 폐장 30분 전) LOC a_qty주 @ 매도1호가 x 1.10 / B = 지정가 b_qty주 @ 평균단가 - $1 (09:45 NY 이후, 보유 1주 이상)
      익절(S)이 체결된 날은 이후 매수 없음.
매수 수량: params.max_buy_usd 가 있으면 A, B 각각 '주문 가격 x 수량 <= max_buy_usd' 안의 최대 주수 (1주도 못 사면 주문 없음). 없으면 a_qty/b_qty 고정(기본 1주).
전량 청산: 폐장 30분 전 EMA20>EMA60 이고 현재가<EMA20 이면 미체결 전부 취소 후 전량 매도 (params.exit_enabled=false 로 끔).
매도: S = 09:30 NY 이후 지정가 @ 평균단가 x tp_multiplier(기본 1.25), 수량 = floor(보유 x tp_sell_fraction(기본 0.20)), 하루 1건, 사이클당 1회. 5주 미만 보유면 매도 안 함.
"""
from .ant import Strategy as _Ant        # QQQM 규칙 + params.max_buy_usd 한도 수량 (ANT 와 같은 방식)


class Strategy(_Ant):
    label = "NVDA"
