"""SSO/SDS 전환 전략 (sso_pro = SSO[ProShares Ultra S&P500 2x] 쪽, sds_pro = SDS[UltraShort S&P500 2x] 쪽).
규칙은 qld_pro 와 동일, 종목만 다르다 (매수 2주 [템플릿 a_qty], 익절 평단 x 1.10).
신호: SSO 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
sso_pro: 상승 -> SSO LOC 매수 / 하락 -> 보유 SSO 전량 매도.  sds_pro: 하락 -> SDS LOC 매수 / 상승 -> 보유 SDS 전량 매도.
기존 `sso` 전략(SSO 단독, QLD 규칙)과 같은 종목이라 동시에 켤 수 없다."""
from .tqqq_pro import ProStrategy


class Strategy(ProStrategy):
    long_side = True
    label = "SSO_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SSO", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
