"""[k2 2026-11-27] SPCX 개별 종목 전략 — 규칙은 k2 QLD 전략(qld.py)과 동일, 종목만 SPCX.
20일 사이클, A(장마감 30~10분 전 LOC 매도호가x1.10) + B(2회차부터 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20% 매도(사이클당 1회).
설정값(예산·익절 배수 등)은 qt_config_k2.json 의 spcx_qld 항목에서 읽는다. QLD 규칙을 고치면 이 전략에도 같이 적용된다."""
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "SPCX_QLD"
