"""SPXS 쪽 전략 (spxl_pro 와 한 쌍). 신호는 SPXL EMA10/EMA20: 하락/중립이면 SPXS LOC 1주 매수, 상승이면 보유 SPXS 전량 매도."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = False
    label = "SPXS_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SPXL", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
