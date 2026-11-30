"""[k2] AVS 쪽 전략 (avgo_pro 와 함께 동작, AVS = Direxion Daily AVGO Bear 1X). 로직은 tsls_pro / psq_pro 와 동일.
하락/중립 -> AVS LOC 매수(AVGO 1주 가격 안 최대 주수), 상승 -> 보유 AVS 전량 매도.
AVGO 1주 > pause_budget_krw(avgo_pro 의 a_budget_krw 와 같은 값)이면 매수·매도 정지."""
from .psq_pro import Strategy as _Short


class Strategy(_Short):
    label = "AVS_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "AVGO", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
