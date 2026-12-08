"""[k2 2026-12-08] GOOGL 개별 종목 전략 — 규칙은 k2 QLD 전략(qld.py)과 동일, 종목만 GOOGL (spcx_qld 와 같은 방식).
20일 사이클, A(장마감 30~10분 전 LOC 매도호가x1.10) + B(2회차부터 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20%(사이클당 1회),
전량 청산 X(폐장 25~10분 전, EMA20>EMA60 이고 현재가<EMA20). 설정값은 qt_config_k2.json 의 googl_qld 항목.
GOOGL 은 NQ60 대상 종목이라, 켤 때 nq60_googl 은 꺼야 한다 (qt.k2_pair_on googl_qld 가 같이 끈다)."""
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "GOOGL_QLD"
