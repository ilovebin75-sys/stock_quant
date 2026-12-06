"""[k2 2026-12-05] SCHD_QLD_NOEXIT (옛 이름 schd_qld_new) — bin nvda_qld_new 규칙에서 전량 청산을 뺀 것을 k2 QLD 전략(qld.py) 위에 얹은 SCHD 전략.
기본 규칙은 k2 qld.py 와 같다: 20거래일 사이클, A(마감 30~10분 전 LOC 매도1호가 x1.10, 익절가-$0.01 이하),
B(2회차부터 09:45 NY 이후 평단-$1 지정가), 수량 = order_budget_krw 안의 최대 주수,
익절 S = 평단 x tp_multiplier(이 전략 1.15, 2026-12-06 1.30에서 변경) 에 보유 20%(사이클당 1회, 5주 미만이면 없음),
전량 청산 X 는 쓰지 않는다 (2026-12-05 Kevin 요청, 설정 params.exit_enabled=false).

추가 규칙 — MACD 구간 매수 (params.macd_gate, 기본 켜짐; false 면 k2 qld 와 같다):
  - 전일 종가 기준 MACD(12,26,9) > 시그널(골든크로스 이후)인 날에만 A·B 매수 주문을 낸다 (사이클 중 매일).
  - 데드크로스(MACD <= 시그널)이거나 데이터가 없으면 그날 A·B 는 내지 않는다. 익절 S·청산 X 는 MACD 와 무관.
  - 첫 매수도 골든크로스가 될 때까지 기다린다.
주의(근사): 회차는 엔진이 거래일 수로 세므로 데드크로스 날도 회차는 올라간다.
설정값은 qt_config_k2.json 의 schd_qld_noexit 항목."""
from ...core.common import hhmm
from .qld import Strategy as _Qld


class Strategy(_Qld):
    label = "SCHD_QLD_NOEXIT"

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
                out.append({"signal": "SCHD_NOEXIT_DATA_UNAVAILABLE"})
            elif m <= sg:
                out.append({"signal": "SCHD_NOEXIT_DEAD_CROSS_NO_BUY", "macd": str(m), "macd_signal": str(sg)})
            else:
                out.append({"signal": "SCHD_NOEXIT_GOLDEN_BUY_OK", "macd": str(m), "macd_signal": str(sg)})
        return out

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        if self._gate_on():
            base = f"{base} · [MACD 구간 매수] 전일 MACD>시그널(골든크로스)일 때만 A/B 매수, 데드크로스면 매수 보류 (익절·청산은 그대로)"
        return base
