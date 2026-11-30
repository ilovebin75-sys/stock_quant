"""SSG 쪽 전략 (usd_pro 와 한 쌍). 신호는 USD EMA10/EMA20: 하락/중립이면 SSG LOC 3주 매수, 상승이면 보유 SSG 전량 매도. 익절 평단 x 1.10."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = False
    label = "SSG_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "USD", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
