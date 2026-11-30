"""QID 쪽 전략 (qld_pro 와 한 쌍). 신호는 QLD EMA10/EMA20: 하락/중립이면 QID LOC 2주 매수, 상승이면 보유 QID 전량 매도."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = False
    label = "QID_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "QLD", "signal_exchange": "NYSE", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
