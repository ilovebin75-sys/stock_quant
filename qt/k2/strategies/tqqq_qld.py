"""[k2 2026-11-29] TQQQ 를 QLD 규칙으로 매매하는 전략 — 규칙은 k2 QLD 전략(qld.py)과 동일, 종목만 TQQQ.
20일 사이클, A(장마감 30~10분 전 LOC 매도호가x1.10) + B(2회차부터 평단-$1 지정가), 익절 평단 x tp_multiplier 에 보유 20% 매도(사이클당 1회),
전량 청산 X(장마감 25분 전 EMA20>EMA60 이고 현재가<EMA20 이면 미체결 취소 후 전량 매도).
기존 tqqq 전략(40회 사이클, 전량 익절)과 같은 종목이라 둘 중 하나만 켠다. 설정값은 qt_config_k2.json 의 tqqq_qld 항목.
[2026-12-11] 부분 매도 P1/P2/P3 (params.ema_sell_enabled, 기본 꺼짐) — bin tqqq_qld 와 같은 규칙, 판정 시간창은 이 전략의 청산(X) 시간창(폐장 25분 전~10분 전)과 같다:
  EMA20>EMA60 상승 구간에서 오늘 시가의 위치로 한 단계만 본다.
  P1 시가>EMA5 이고 현재가<EMA5 -> 보유의 10% / P2 EMA10<시가<=EMA5 이고 현재가<EMA10 -> 20% / P3 EMA20<시가<=EMA10 이고 현재가<EMA20 -> 20%.
  각 단계는 사이클당 1회(체결 기준), 청산 X 가 걸리는 날은 X 가 우선, 매도하는 날은 A/B 주문 없음(미체결 S/B/A 는 먼저 취소). EMA 기준값은 직전 거래일까지 완결 봉.
  오늘 시가를 못 받으면 P 주문 없음(P_OPEN_UNAVAILABLE). 매도가 = 매수호가 x exit_sell_multiplier(0.97), 수량 = 내림(보유 x 비율), 최소 1주."""
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "TQQQ_QLD"
    SIG_PREFIX = "TQQQ_P"
