"""[k2] METD 쪽 전략 (meta_pro 와 한 쌍, METD = 메타 1배 인버스). 로직은 tsls_pro / psq_pro 와 동일, 종목만 다르다.
하락/중립 -> METD LOC 매수(META 1주 가격 안 최대 주수), 상승 -> 보유 METD 전량 매도.
META 1주 > pause_budget_krw(meta_pro 의 a_budget_krw 와 같은 값)이면 매수·매도 정지."""
from .psq_pro import Strategy as _Short


class Strategy(_Short):
    label = "METD_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "META", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
