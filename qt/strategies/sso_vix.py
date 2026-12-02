"""SSO VIX 분할매수 전략 (평소엔 SSO 를 사지 않다가 VIX 가 오를 때만 사고, 안정되면 전량 매도).
신호 = 폐장 30분 전~10분 전(15:30~15:50 NY, 조기폐장일은 앞당김)의 VIX 현재값(Yahoo ^VIX 1분봉, 실패 시 Cboe 지연 시세). 그 시각 값을 오늘 종가로 본다.
  매수: VIX 가 단계 기준(기본 20 / 25 / 30) 이상이면 아직 안 산 단계를 산다. 각 단계는 한 사이클에 한 번만(체결 이력으로 확인), 사이클은 전량 매도로 끝난다.
        하루 최대 매수 = 한 단계 예산(기본 100만원). 같은 날 여러 단계 기준에 동시에 닿으면(예: 첫날 VIX 가 바로 30 이상) 그날 도달한 모든 단계를
        소진된 것으로 치고 1번만 산다(가장 높은 도달 단계 슬롯으로 기록, 그 이하 단계도 산 것으로 간주). 이후 더 높은 기준에 닿을 때만 추가 매수한다.
        한 단계 수량 = 예산 / (매도1호가 x 환율) 내림 (1주도 못 사면 주문 없음). 지정가 = 매도1호가 x 1.03.
  청산: 보유 중이고 그 시각 VIX <= 청산 기준(기본 15) 이면 즉시 보유 전량 매도(슬롯 X, 지정가 = 매수1호가 x 0.97 = 사실상 즉시 체결).
        하루 중 잠깐 15 아래였다가 올라온 것이 아니라, 판단 시각의 값이 15 이하이면 청산한다(확인/대기 없음). 청산하는 날은 매수 없음.
        청산이 체결되면 단계가 초기화되어 다음 급등 때 다시 1단계부터 시작한다. 손절/익절 배수는 없다.
VIX 값을 못 가져오거나 vix_max_age_min(기본 20분)보다 오래됐으면 그날 그 실행은 주문 없음 (전일 종가로 대체하지 않음, 창 안에서 다음 실행에 재시도).
설정(params): tiers [20,25,30], tier_budget_krw 1000000, exit_vix 15, fx_krw_per_usd (보유가 없을 때 쓰는 환율, 기본 1450; 보유가 있으면 키움 잔고의 환율),
  buy_multiplier 1.03, exit_sell_multiplier 0.97, a_start_ny 15:30, a_end_ny 15:50."""
from decimal import ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec
from ..core.types import OrderPlan
from .base import BaseStrategy

LIVE_STATES = ("ACKED", "PARTIAL", "UNKNOWN", "RESERVED")


def cycle_tiers(rows, today):
    """저널로 현재 사이클에서 이미 산 단계 번호 집합을 다시 만든다. 체결된 T<k> 매수(또는 오늘 접수 중인 주문)가 있으면 1~k 단계는 모두 산(소진된) 것,
    체결된 X 매도가 있으면 사이클이 끝난 것이므로 초기화. (여러 단계에 동시에 닿은 날은 가장 높은 단계 슬롯 하나로 기록됨)"""
    bought = set()
    for it in sorted(rows, key=lambda r: (r["trading_day"], r.get("slot", ""))):
        slot = str(it.get("slot", ""))
        if it["side"] == "BUY" and slot.startswith("T") and slot[1:].isdigit():
            if (it.get("filled_qty") or 0) > 0 or (it["state"] in LIVE_STATES and it["trading_day"] == today):
                bought |= set(range(1, int(slot[1:]) + 1))
        elif it["side"] == "SELL" and slot == "X" and (it.get("filled_qty") or 0) > 0:
            bought = set()
    return bought


class Strategy(BaseStrategy):
    label = "SSO_VIX"
    cycle_len = 20                                   # 회차 개념은 없음 (공통 엔진 호환용)

    def _p(self, key, default=None):
        return self.params.get(key, default)

    # ---- 설정 ----------------------------------------------------------------------------------
    def tiers(self):
        t = self._p("tiers", [20, 25, 30])
        if (not isinstance(t, list) or not 1 <= len(t) <= 6 or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in t)
                or any(not 5 <= x <= 80 for x in t) or any(b <= a for a, b in zip(t, t[1:]))):
            raise Blocked("TIERS_INVALID")
        return [float(x) for x in t]

    def exit_vix(self):
        v = self._p("exit_vix", 15)
        if isinstance(v, str):                       # set_param 이 값을 문자열로 저장하므로 숫자 문자열은 허용 ("15" -> 15)
            try:
                v = float(v.strip())
            except ValueError:
                raise Blocked("EXIT_VIX_INVALID")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 5 <= v < self.tiers()[0]:
            raise Blocked("EXIT_VIX_INVALID")
        return float(v)

    def _window(self, ctx):
        return self.in_entry_window(ctx)             # 15:30~15:50 NY (a_start_ny/a_end_ny), 조기폐장일은 앞당김

    def wants_vix(self, ctx):
        return self._window(ctx)

    # ---- 신호 ----------------------------------------------------------------------------------
    def vix_signal(self, ctx):
        """(시각 문자열, VIX 값) 또는 None (값 없음/오래됨). 엔진이 신선도(vix_max_age_min)를 이미 검사해 넣어 준다."""
        q = ctx.vix_now
        if not q or not q.get("value") or not q["value"] > 0:
            return None
        return q["time"].strftime("%H:%M"), float(q["value"])

    def _qty(self, ctx):
        budget = dec(self._p("tier_budget_krw", 1000000), "TIER_BUDGET_KRW")
        fx = ctx.fx_krw_per_usd if ctx.fx_krw_per_usd and ctx.fx_krw_per_usd > 0 else dec(self._p("fx_krw_per_usd", 1450), "FX")
        if budget <= 0 or fx <= 0:
            raise Blocked("TIER_BUDGET_INVALID")
        one = ctx.ask * fx
        qty = int(budget // one)
        if qty < 1:
            return 0, f"BUDGET_BELOW_ONE_SHARE|one_share_krw={one:.0f}|budget_krw={budget:.0f}"
        return min(qty, 1000), f"예산 {budget:.0f}원 / 1주 {one:.0f}원 (환율 {fx})"

    def _bought(self, ctx):
        today = ctx.now_ny.strftime("%Y%m%d")
        if ctx.shares < 1 and not any(it["state"] in LIVE_STATES for it in ctx.history_rows if it["trading_day"] == today):
            return set()                                                # 보유가 없고 접수 중인 주문도 없으면 사이클이 끝난 것
        return cycle_tiers(ctx.history_rows, today)

    def plan_orders(self, ctx):
        if not self._window(ctx):
            return []
        sig = self.vix_signal(ctx)
        if sig is None:
            return []                                                   # 신호 없음: 주문 없음
        at, vix = sig
        if vix <= self.exit_vix():
            if ctx.shares < 1 or "X" in ctx.existing_slots_today:
                return []
            px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if px <= 0:
                raise Blocked("EXIT_SELL_PRICE_NONPOSITIVE")
            return [OrderPlan("X", "SELL", ctx.shares, "LIMIT", px, f"VIX {at} {vix:.2f} <= {self.exit_vix():g} 전량 청산")]
        if any(sl.startswith("T") for sl in ctx.existing_slots_today):
            return []                                                   # 하루 최대 한 단계(예산 한도): 오늘 이미 매수 주문을 냈으면 더 없음
        pend = self.pending(ctx, vix)
        if not pend:
            return []
        k, level = pend[-1]                                             # 오늘 도달한 가장 높은 안 산 단계 (낮은 단계들도 함께 소진)
        qty, note = self._qty(ctx)
        px = (ctx.ask * dec(self._p("buy_multiplier", "1.03"), "BUY_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
        lows = f" · 1~{k}단계 모두 소진" if len(pend) > 1 or k > 1 and not self._bought(ctx) else ""
        text = note if qty < 1 else f"VIX {at} {vix:.2f} >= {level:g} ({k}단계{lows}) {note}"      # qty 0 은 엔진이 BUDGET_BELOW_ONE_SHARE 로 인식
        return [OrderPlan(f"T{k}", "BUY", qty, "LIMIT", px, text)]

    def pending(self, ctx, vix):
        """VIX 가 기준 이상인데 아직 안 산 단계 [(번호, 기준)] (낮은 단계 먼저)."""
        bought = self._bought(ctx)
        return [(k, lv) for k, lv in enumerate(self.tiers(), start=1) if vix >= lv and k not in bought]

    def sell_signals(self, ctx):
        if not self._window(ctx):
            return []
        sig = self.vix_signal(ctx)
        if sig is None:
            return [{"signal": "SSO_VIX_DATA_UNAVAILABLE", "note": "VIX 현재값을 확인하지 못했거나 오래돼서 주문 없음 (창 안에서 다음 실행에 재시도)"}]
        at, vix = sig
        if vix <= self.exit_vix():
            act = "SELL_ALL" if ctx.shares >= 1 else None
        else:
            pend = self.pending(ctx, vix)
            act = None
            if pend and not any(sl.startswith("T") for sl in ctx.existing_slots_today):
                act = f"BUY T{pend[-1][0]}" + (f" (도달한 {pend[0][0]}~{pend[-1][0]}단계 모두 소진)" if len(pend) > 1 else "")
        return [{"signal": "SSO_VIX", "vix_time": at, "vix": f"{vix:.2f}", "action": act}]

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        t = "/".join(f"{x:g}" for x in self.tiers())
        base = (f"[VIX 분할] 폐장 30분 전 VIX 가 {t} 이상이면 단계마다 {dec(self._p('tier_budget_krw', 1000000), 'B'):,.0f}원어치 매수(단계별 1회, 하루 최대 100만원, 같은 날 여러 단계 도달 시 모두 소진), "
                f"{self.exit_vix():g} 이하면 보유 전량 매도")
        if not sell_enabled:
            return base + " - 설정에서 매도가 꺼져 있어 청산 매도는 나가지 않습니다"
        return base
