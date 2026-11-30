"""SPXL/SPXS 전환 전략 (spxl_pro = SPXL[S&P500 3x] 쪽, spxs_pro = SPXS[S&P500 인버스 3x] 쪽). 규칙은 soxl_pro 와 동일, 종목만 다르다.
신호: SPXL 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
spxl_pro: 상승 -> SPXL LOC 1주 매수 / 하락 -> 보유 SPXL 전량 매도.  spxs_pro: 하락 -> SPXS LOC 1주 매수 / 상승 -> 보유 SPXS 전량 매도.
익절(S): 매도호가 >= 평균단가 x 1.12 (5분 확인). 전환 매도(X): bid x 0.97 지정가.
기존 `spxl` 전략(SPXL 단독, TQQQ 규칙)과 같은 종목이라 동시에 켤 수 없다."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = True
    label = "SPXL_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SPXL", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
