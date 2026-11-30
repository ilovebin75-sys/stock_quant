"""[k2] SPCX/DSPC 롱숏 전환 전략 — SPCX(SpaceX) 쪽 (dspc_pro 와 한 쌍). 로직은 tsla_pro / qqqm_pro 와 동일, 종목만 다르다.
신호: SPCX 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20.
상승 -> SPCX LOC 매수(a_budget_krw 안 최대 주수), 보유 DSPC 전량 매도 / 하락 -> DSPC 매수(SPCX 1주 금액), 보유 SPCX 전량 매도.
익절: 장중 5분마다 매도호가 >= 평단 x tp_multiplier 이면 전량 매도 (배수는 백테스트로 정함).
정지·홀딩: SPCX 1주 > a_budget_krw 이면 SPCX/DSPC 매수·매도 정지, 보유 SPCX 홀딩. 홀딩 중 15:30 현재가 < 일목 전환선
  또는 < 구름 하단이면 SPCX 전량 매도. 다시 1주 이상 살 수 있으면 기본 방식.
주의: SPCX 는 2026년 상장, DSPC(Leverage Shares 1x Short SPCX, Cboe BZX)는 2026-08-27 설정으로 일봉 이력이 짧고 거래량이 적다."""
from .qqqm_pro import Strategy as _Long


class Strategy(_Long):
    label = "SPCX_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "SPCX", "signal_exchange": "NASDAQ", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)
