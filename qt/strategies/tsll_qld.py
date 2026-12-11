"""TSLL_QLD — bin 계좌의 TSLL(Direxion 테슬라 2배)을 qld(qld_new)와 똑같은 규칙으로 매매하는 전략 (종목만 TSLL).
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20%(사이클당 1회),
전량(50%) 청산 X(EMA20>EMA60 이고 현재가<EMA20), 부분 매도 P1/P2/P3 (params.ema_sell_enabled).
주문 1건 금액: params.order_budget_krw(원) 안의 최대 주수 = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)), 1주도 못 사면 주문 없음.
같은 종목의 tsll(기존 전략)와 겹쳐 켜면 설정 검증이 거부한다. 설정값은 qt_config.json 의 tsll_qld 항목."""
from .qld_new import Strategy as _Qld


class Strategy(_Qld):
    label = "TSLL_QLD"
