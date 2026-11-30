"""SOXS 쪽 전략 (soxl_pro 와 한 쌍). 신호는 SOXL EMA10/EMA20: 하락/중립이면 SOXS LOC 2주 매수, 상승이면 보유 SOXS 전량 매도."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = False
    label = "SOXS_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SOXL", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
