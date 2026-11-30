"""[k2] PSQ 쪽 전략 (qqqm_pro 와 한 쌍, PSQ = 나스닥100 1배 인버스). 신호는 QQQM EMA10/EMA20:
하락/중립이면 PSQ LOC 매수, 상승이면 보유 PSQ 전량 매도. 규칙 전체는 qqqm_pro.py / pro_base.py 참고.
매수 수량 [2026-11-22]: QQQM 1주 가격(신호 계산에 쓴 그 시각 QQQM 호가 중간값) 안에서 살 수 있는 PSQ 최대 주수
  = 내림(QQQM 가격 x budget_signal_shares(기본 1) / PSQ 매도1호가). 1주도 못 사면 매수 건너뜀.
정지 [2026-11-22]: QQQM 1주가 pause_budget_krw(qqqm_pro 의 a_budget_krw 와 같은 45만원)를 넘으면 PSQ 도 매수/매도(A, X, S) 정지.
  PSQ 를 보유 중이면 장중에도 QQQM 가격을 조회해 정지 여부를 판단한다."""
from decimal import ROUND_FLOOR

from ...core.common import Blocked, dec, hhmm
from .pro_base import ProStrategy
from .qqqm_pro import qqqm_affordable


class Strategy(ProStrategy):
    long_side = False
    label = "PSQ_PRO"

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "QQQM", "signal_exchange": "NASDAQ", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)

    def _buy_qty(self, ctx):
        if self._p("a_budget_krw") not in (None, ""):
            return super()._buy_qty(ctx)                                    # 원화 예산을 명시하면 기존 방식
        n = self._int("budget_signal_shares", 1, 1, 100)
        ref = (ctx.trend or {}).get("signal_price")
        if ref is None or ref <= 0 or ctx.ask <= 0:
            raise Blocked("PSQ_BUDGET_SIGNAL_PRICE_MISSING")
        budget = dec(ref, "SIGNAL_PRICE") * n                               # QQQM n주 금액(USD)
        qty = int((budget / ctx.ask).to_integral_value(rounding=ROUND_FLOOR))
        if qty < 1:
            return 0, f"BUDGET_BELOW_ONE_SHARE|qqqm_x{n}=${budget:.2f}|psq=${ctx.ask}"
        return min(qty, 1000), f"ask*1.10 budget QQQM {n}주 ${budget:.2f} / PSQ ${ctx.ask}"

    # ---- 정지 (QQQM 1주 > 예산) ----
    def paused(self, ctx):
        n = qqqm_affordable((ctx.trend or {}).get("signal_price"), self.params)
        return None if n is None else n < 1

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or (ctx.shares >= 1 and ctx.now_ny.time() >= hhmm(self._p("s_start_ny", "09:30")))

    def plan_orders(self, ctx):
        if self.paused(ctx):
            return []                                                       # QQQM 정지·홀딩 중: PSQ 도 매수/매도 없음
        return super().plan_orders(ctx)

    def budget_status(self, snap):
        b = dec(self.params.get("pause_budget_krw", "450000"), "BUDGET")
        fx = dec(self.params.get("fx_krw_per_usd", "1400"), "FX")
        return (f"[예산] {self.signal_symbol} 1주 가격만큼 {self.symbol} 매수. {self.signal_symbol} 1주가 ₩{b:,.0f}"
                f"(${(b / fx):,.2f})를 넘으면 함께 정지 ({self.signal_symbol} 항목의 [예산] 줄 참고)")

    def sell_signals(self, ctx):
        if self.paused(ctx):
            return [{"signal": self.label + "_PAUSED", "note": f"{self.signal_symbol} 1주 > 예산: 롱/숏 매수·매도 정지"}]
        return super().sell_signals(ctx)
