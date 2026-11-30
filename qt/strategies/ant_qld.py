"""ANT(Anthropic) 를 QLD 규칙으로 매매하는 전략 — 규칙은 tqqq_qld.py / spcx_qld.py (QLD 규칙 + 전량 청산 X)와 동일하고 종목만 ANT.
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier(기본 1.30) 에 보유 20% (사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액: params.order_budget_krw(원) 안의 최대 주수 = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)), 1주도 못 사면 주문 없음. 없으면 max_buy_usd(달러) 또는 고정 수량.
기존 ant 전략(40회 사이클, QQQM 규칙)과 같은 종목이라 둘 중 하나만 켠다 (켜진 것끼리 겹치면 설정 검증이 거부). 설정값은 qt_config.json 의 ant_qld 항목."""
from .tqqq_qld import Strategy as _Tqqq


class Strategy(_Tqqq):
    label = "ANT_QLD"
