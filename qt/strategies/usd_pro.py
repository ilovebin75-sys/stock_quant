"""USD/SSG 전환 전략 (usd_pro = USD[ProShares Ultra Semiconductors 2x] 쪽, ssg_pro = SSG[UltraShort Semiconductors 2x] 쪽).
규칙은 qld_pro/tqqq_pro 와 동일, 종목만 다르다 (매수 3주 [템플릿 a_qty], 익절 평단 x 1.10).
신호: USD 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
usd_pro: 상승 -> USD LOC 3주 매수 / 하락 -> 보유 USD 전량 매도.  ssg_pro: 하락 -> SSG LOC 3주 매수 / 상승 -> 보유 SSG 전량 매도.
신호 종목 거래소는 설정 params.signal_exchange (USD 상장 거래소와 같아야 함)."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = True
    label = "USD_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "USD", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
