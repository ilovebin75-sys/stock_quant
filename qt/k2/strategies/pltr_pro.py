"""[k2] 팔란티어 롱숏전략 — PLTR 쪽 (pltd_pro 와 함께 동작). 로직은 tsla_pro / qqqm_pro 와 동일, 종목만 다르다.
신호: PLTR 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20.
상승 -> PLTR LOC 매수(a_budget_krw 안 최대 주수), 보유 PLTD 전량 매도 / 하락 -> PLTD 매수(PLTR 1주 금액), 보유 PLTR 전량 매도.
익절: 장중 5분마다 매도호가 >= 평단 x tp_multiplier 이면 전량 매도.
정지·홀딩: PLTR 1주 > a_budget_krw 이면 PLTR/PLTD 매수·매도 정지, 보유 PLTR 홀딩. 홀딩 중 15:30 현재가 < 일목 전환선
  또는 < 구름 하단이면 PLTR 전량 매도. 다시 1주 이상 살 수 있으면 기본 방식."""
from .qqqm_pro import Strategy as _Long


class Strategy(_Long):
    label = "PLTR_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "PLTR", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
