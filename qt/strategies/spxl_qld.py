"""SPXL(S&P500 3배, NYSE Arca) 를 QLD 규칙으로 매매하는 전략 — 규칙은 spcx_qld.py(QLD 규칙 + 한도 수량 + 전량 청산 X)와 동일하고 종목만 SPXL.
K2 계좌의 upro_qld 와 같은 방식(종목만 다름). 20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가),
익절 평단 x tp_multiplier(기본 1.30) 에 보유 20% 매도(사이클당 1회), 전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액은 params.max_buy_usd(달러) 안의 최대 주수. 설정값은 qt_config.json 의 spxl_qld 항목."""
from .spcx_qld import Strategy as _Spcx


class Strategy(_Spcx):
    label = "SPXL_QLD"
