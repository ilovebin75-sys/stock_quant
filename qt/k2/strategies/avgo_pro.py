"""[k2] 브로드컴 롱숏전략 — AVGO 쪽 (avs_pro 와 함께 동작). 로직은 tsla_pro / qqqm_pro 와 동일, 종목만 다르다.
신호: AVGO 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20.
상승 -> AVGO LOC 매수(a_budget_krw 안 최대 주수), 보유 AVS 전량 매도 / 하락 -> AVS 매수(AVGO 1주 금액), 보유 AVGO 전량 매도.
익절: 장중 5분마다 매도호가 >= 평단 x tp_multiplier 이면 전량 매도.
정지·홀딩: AVGO 1주 > a_budget_krw 이면 AVGO/AVS 매수·매도 정지, 보유 AVGO 홀딩. 홀딩 중 15:30 현재가 < 일목 전환선
  또는 < 구름 하단이면 AVGO 전량 매도. 다시 1주 이상 살 수 있으면 기본 방식."""
from .qqqm_pro import Strategy as _Long


class Strategy(_Long):
    label = "AVGO_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "AVGO", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
