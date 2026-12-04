"""NVDA_QLD_NEW — nvda_qld(QLD 규칙 + 전량 청산 X) 에 'MACD 골든크로스 구간에서만 매수' 규칙을 더한 전략.
규칙은 nvda_qld.py / spcx_qld.py 와 같다: 20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10), B(2회차부터 09:45 NY 이후 평단-$1 지정가),
익절 평단 x tp_multiplier(기본 1.30) 에 보유 20%(사이클당 1회, 5주 미만이면 없음), 전량 청산 X(EMA20>EMA60 이고 현재가<EMA20).

추가 규칙 — MACD 구간 매수 (params.macd_gate, 기본 켜짐; false 로 끄면 nvda_qld 와 같다):
  - 전일 종가 기준 MACD(12,26,9) > 시그널(골든크로스 이후)인 날에만 A 와 B 매수 주문을 낸다 (1회차뿐 아니라 사이클 중 매일).
  - 데드크로스(MACD <= 시그널)이거나 데이터가 없으면 그날 A/B 는 내지 않는다. 익절 S·청산 X 는 MACD 와 무관하게 평소대로.
  - 1회차(첫 매수) 대기: 골든크로스가 될 때까지 첫 A 를 내지 않는다.
주의(근사): 사이클 회차는 엔진이 거래일 수로 세므로, 데드크로스 날도 회차는 올라간다. (백테스트의 '데드크로스 날은 회차 정지' 와 다른 점)
기존 nvda(QQQM 규칙)·nvda_qld 와 같은 종목이라 켜진 것끼리 겹치면 설정 검증이 거부한다. 설정값은 qt_config.json 의 nvda_qld_new 항목."""
from ..core.common import hhmm
from .nvda_qld import Strategy as _Nvda


class Strategy(_Nvda):
    label = "NVDA_QLD_NEW"

    def _gate_on(self):
        return self._p("macd_gate", True) is not False

    def _gate_time(self, ctx):
        """오늘 A 또는 B 를 낼 시각인가 (아직 안 낸 것이 있을 때)."""
        if not self._gate_on():
            return False
        a = self._a_window(ctx) and "A" not in ctx.existing_slots_today
        b = (ctx.cycle_day >= 2 and ctx.shares >= 1 and "B" not in ctx.existing_slots_today
             and ctx.now_ny.time() >= hhmm(self._p("b_start_ny", "09:45")))
        return a or b

    def wants_trend(self, ctx):
        return super().wants_trend(ctx) or self._gate_time(ctx)

    def plan_orders(self, ctx):
        plans = super().plan_orders(ctx)
        if self._gate_on() and any(p.slot in ("A", "B") for p in plans) and self._macd_ok(ctx) is not True:
            plans = [p for p in plans if p.slot not in ("A", "B")]        # 데드크로스/데이터 없음: 매수 보류 (S, X 는 그대로)
        return plans

    def sell_signals(self, ctx):
        out = super().sell_signals(ctx)
        if self._gate_time(ctx):
            t = ctx.trend or {}
            m, sg = t.get("macd"), t.get("macd_signal")
            if m is None or sg is None:
                out.append({"signal": "NVDA_NEW_DATA_UNAVAILABLE"})
            else:
                out.append({"signal": "NVDA_NEW_MACD_OK" if m > sg else "NVDA_NEW_WAIT_MACD",
                            "macd": f"{m:.4f}", "macd_signal": f"{sg:.4f}"})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if self._gate_on():
            base = f"{base} · [MACD 구간 매수] 전일 MACD>시그널(골든크로스)일 때만 A/B 매수, 데드크로스면 매수 보류 (익절·청산은 그대로)"
        return base
