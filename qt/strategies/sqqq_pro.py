"""SQQQ 쪽 전략 (tqqq_pro 와 한 쌍). 규칙 전체 설명은 tqqq_pro.py 참고.
신호는 TQQQ EMA10/EMA20 기준: EMA10 <= EMA20 이면 SQQQ LOC 2주 매수, EMA10 > EMA20 이면 보유 SQQQ 전량 매도."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = False
    label = "SQQQ_PRO"
