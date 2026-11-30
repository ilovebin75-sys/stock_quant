"""SOXL/SOXS 전환 전략 (soxl_pro = SOXL 쪽, soxs_pro = SOXS 쪽). 규칙은 tqqq_pro.py 와 동일, 종목만 다르다.
신호: SOXL 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
soxl_pro: 상승 -> SOXL LOC 2주 매수 / 하락 -> 보유 SOXL 전량 매도.  soxs_pro: 하락 -> SOXS LOC 2주 매수 / 상승 -> 보유 SOXS 전량 매도.
익절(S): 매도호가 >= 평균단가 x 1.12 (5분 확인). 전환 매도(X): bid x 0.97 지정가.
신호 종목 거래소는 설정 params.signal_exchange (SOXL 상장 거래소와 같아야 함)."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = True
    label = "SOXL_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SOXL", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
