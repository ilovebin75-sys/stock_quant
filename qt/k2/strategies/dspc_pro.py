"""[k2] DSPC 쪽 전략 (spcx_pro 와 한 쌍, DSPC = Leverage Shares 1x Short SPCX Daily ETF). 로직은 tsls_pro / psq_pro 와 동일.
하락/중립 -> DSPC LOC 매수(SPCX 1주 가격 안 최대 주수), 상승 -> 보유 DSPC 전량 매도.
SPCX 1주 > pause_budget_krw(spcx_pro 의 a_budget_krw 와 같은 값)이면 매수·매도 정지."""
from .psq_pro import Strategy as _Short


class Strategy(_Short):
    label = "DSPC_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SPCX", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
