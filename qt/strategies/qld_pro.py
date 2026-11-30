"""QLD/QID 전환 전략 (qld_pro = QLD 쪽, qid_pro = QID 쪽). 규칙은 tqqq_pro.py 와 동일하고 종목만 다르다.
신호: QLD 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
qld_pro: 상승 -> QLD LOC 2주 매수 / 하락 -> 보유 QLD 전량 매도.  qid_pro: 하락 -> QID LOC 2주 매수 / 상승 -> 보유 QID 전량 매도.
익절(S): 매도호가 >= 평균단가 x 1.10 (+10%) 이면 전량 매도(5분 확인). 전환 매도(X): bid x 0.97 지정가."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = True
    label = "QLD_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "QLD", "signal_exchange": "NYSE", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
