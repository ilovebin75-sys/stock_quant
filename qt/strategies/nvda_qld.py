"""NVDA(엔비디아, NASDAQ) 를 QLD 규칙으로 매매하는 전략 — 규칙은 spcx_qld.py(QLD 규칙 + 전량 청산 X)와 동일하고 종목만 NVDA (spxl_qld 와 같은 방식).
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가),
익절 평단 x tp_multiplier(기본 1.30) 에 보유 20% 매도(사이클당 1회, 5주 미만이면 매도 없음), 전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).
주문 1건 금액은 params.max_buy_usd(달러) 안의 최대 주수 (1주도 못 사면 주문 없음). 처음 진입 조건은 기본으로 쓰지 않음(params.first_entry_gate=true 로 켬).
기존 nvda 전략(QQQM 규칙, 40회 사이클)과 같은 종목이라 둘 다 켜면 겹친다 — 설정 검증이 거부한다. 설정값은 qt_config.json 의 nvda_qld 항목."""
from .spcx_qld import Strategy as _Spcx


class Strategy(_Spcx):
    label = "NVDA_QLD"
