"""QLD_NEW — bin 계좌의 QLD 를 tqqq_qld 와 똑같은 규칙으로 매매하는 전략 (예전 qld 전략(A/B 고정 5주, 청산 없음)을 대체).
20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10) + B(2회차부터 09:45 NY 이후 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20%(사이클당 1회),
전량 청산 X(EMA20>EMA60 이고 현재가<EMA20), 부분 매도 P1/P2/P3 (params.ema_sell_enabled) — 규칙은 tqqq_qld.py 와 같고 종목만 QLD.
주문 1건 금액: params.order_budget_krw(원) 안의 최대 주수 = 내림(예산 / (주문가격 x fx_krw_per_usd, 기본 1400)), 1주도 못 사면 주문 없음.
설정값은 qt_config.json 의 qld 항목 (module = qld_new). 옛 qld.py 는 백테스트 스크립트용으로만 남아 있다."""
from .tqqq_qld import Strategy as _Tqqq


class Strategy(_Tqqq):
    label = "QLD_NEW"
