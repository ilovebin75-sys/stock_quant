"""[k2 2026-11-29] UPRO(S&P500 3배, NYSE Arca)를 QLD 규칙으로 매매하는 전략 — 규칙은 k2 QLD 전략(qld.py)과 동일, 종목만 UPRO.
20일 사이클, A(장마감 30~10분 전 LOC 매도호가x1.10) + B(2회차부터 평단-$1 지정가), 주문 1건 order_budget_krw(50만원) 안 최대 주수,
익절 평단 x tp_multiplier 에 보유 20% 매도(사이클당 1회), 전량 청산 X(장마감 25분 전 EMA20>EMA60 이고 현재가<EMA20 이면 미체결 취소 후 전량 매도).
설정값은 qt_config_k2.json 의 upro_qld 항목."""
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "UPRO_QLD"
