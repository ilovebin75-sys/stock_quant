"""[k2] NFXS 쪽 전략 (nflx_pro 와 한 쌍, NFXS = 넷플릭스 1배 인버스). 로직은 tsls_pro / psq_pro 와 동일, 종목만 다르다.
하락/중립 -> NFXS LOC 매수(NFLX 1주 가격 안 최대 주수), 상승 -> 보유 NFXS 전량 매도.
NFLX 1주 > pause_budget_krw(nflx_pro 의 a_budget_krw 와 같은 값)이면 매수·매도 정지."""
from .psq_pro import Strategy as _Short


class Strategy(_Short):
    label = "NFXS_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "NFLX", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
