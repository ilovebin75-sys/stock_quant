"""[k2] QQQM/PSQ 롱숏 전환 전략 — QQQM 쪽 (psq_pro 와 한 쌍). 기본 규칙은 pro_base.py(= tqqq_pro 복사본)와 같고 종목만 다르다.
신호: QQQM 일봉 완결 봉 + 15:30 NY 현재가로 EMA10/EMA20 (EMA10 > EMA20 상승, 이하 하락/중립).
qqqm_pro: 상승 -> QQQM LOC 매수(a_budget_krw 안 최대 주수) / 하락 -> 보유 QQQM 전량 매도(X, bid x 0.97).
psq_pro : 하락 -> PSQ  LOC 매수(QQQM 1주 금액) / 상승 -> 보유 PSQ 전량 매도.
익절(S): 장중 5분마다 매도호가 >= 평균단가 x tp_multiplier(1.07) 이면 전량 매도. 익절 체결일엔 이후 매수/전환 없음.

[2026-11-22] 정지·홀딩 모드: QQQM 1주가 a_budget_krw(45만원)를 넘어 살 수 있는 수량이 0주가 되면
  qqqm_pro, psq_pro 모두 매수/매도(A, X, S)를 멈추고 보유 QQQM 을 계속 홀딩한다.
  홀딩 중 15:30~15:50 NY 에 현재가가 일목균형표 전환선(9) 아래 이거나 구름 하단 아래이면 보유 QQQM 전량 매도(X).
  가격이 내려와 다시 1주 이상 살 수 있으면 기본 방식으로 돌아간다.
  일목: 전환선 = 최근 9봉(오늘 현재가 포함) (최고+최저)/2, 구름 = 26봉 전에 계산한 선행스팬1/2 (52봉, 이동 26)."""
from decimal import Decimal

from ...core.common import CENT, Blocked, dec, hhmm
from ...core.types import OrderPlan
from .pro_base import ProStrategy


def qqqm_affordable(price, sc_params):
    """QQQM 가격(USD)으로 a_budget_krw 안에서 살 수 있는 주수. 정지 판단용 (min_qty 보장은 무시)."""
    b = dec(sc_params.get("pause_budget_krw", sc_params.get("a_budget_krw", "450000")), "PAUSE_BUDGET_KRW")
    fx = dec(sc_params.get("fx_krw_per_usd", "1400"), "FX")
    if price is None or price <= 0 or fx <= 0:
        return None
    return int(b // (price * fx))


def ichimoku_now(hlc, price, tenkan=9, kijun=26, span_b=52, shift=26):
    """완결 일봉(hlc: (날짜, 고, 저, 종)) + 오늘 현재가 봉으로 오늘의 전환선과 구름 하단. 데이터 부족이면 None."""
    from ...strategies.ichimacd import ichimoku
    if not hlc or price is None or len(hlc) < span_b + shift:
        return None
    hs = [Decimal(x[1]) for x in hlc] + [price]
    ls = [Decimal(x[2]) for x in hlc] + [price]
    cs = [Decimal(x[3]) for x in hlc] + [price]
    x = ichimoku(hs, ls, cs, tenkan, kijun, span_b, shift)[-1]
    if x["tenkan"] is None or x["cloud_bottom"] is None:
        return None
    return {"tenkan": x["tenkan"], "cloud_bottom": x["cloud_bottom"], "cloud_top": x["cloud_top"]}


class Strategy(ProStrategy):
    long_side = True
    label = "QQQM_PRO"
    wants_signal_hlc = True

    def __init__(self, strategy_id, sc):
        sc = {**sc, "params": {"signal_symbol": "QQQM", "signal_exchange": "NASDAQ", "tp_multiplier": "1.10", **sc.get("params", {})}}
        super().__init__(strategy_id, sc)

    def _buy_qty(self, ctx):
        """a_budget_krw 안 최대 주수. min_qty(기본 0) 를 주면 그 수량은 보장."""
        qty, note = super()._buy_qty(ctx)
        m = self._int("min_qty", 0, 0, 100)
        if qty < m:
            return m, f"ask*1.10 최소 {m}주 보장 (예산 부족분 초과 허용)"
        return qty, note

    # ---- 정지·홀딩 모드 ----
    def paused(self, ctx):
        n = qqqm_affordable(ctx.ask, self.params)
        return n is not None and n < 1

    def _ichi_exit(self, ctx):
        price = (ctx.trend or {}).get("signal_price") or ctx.bid
        x = ichimoku_now((ctx.trend or {}).get("hlc"), price)
        if x is None:
            return None, None
        why = [k for k, hit in (("below_tenkan", price < x["tenkan"]), ("below_cloud", price < x["cloud_bottom"])) if hit]
        return why, {**x, "price": price}

    def wants_trend(self, ctx):
        if self.paused(ctx):
            return self._window(ctx) and ctx.shares >= 1 and "X" not in ctx.existing_slots_today
        return super().wants_trend(ctx)

    def plan_orders(self, ctx):
        if not self.paused(ctx):
            return super().plan_orders(ctx)
        if not (self._window(ctx) and ctx.shares >= 1 and "X" not in ctx.existing_slots_today):
            return []                                                     # 정지: 매수/익절/전환 없음, 홀딩
        why, _ = self._ichi_exit(ctx)
        if not why:
            return []                                                     # 일목 데이터 없음 또는 조건 미해당: 홀딩
        px = (ctx.bid * dec(self._p("flip_sell_multiplier", "0.97"), "FLIP_MULT")).quantize(CENT)
        if px <= 0:
            raise Blocked("ICHI_EXIT_PRICE_NONPOSITIVE")
        return [OrderPlan("X", "SELL", ctx.shares, "LIMIT", px, "정지 중 일목 이탈(" + "+".join(why) + ") 전량 매도")]

    def sell_signals(self, ctx):
        if not self.paused(ctx):
            return super().sell_signals(ctx)
        out = [{"signal": self.label + "_PAUSED_HOLD", "note": f"{self.signal_symbol} 1주 ${ctx.ask} > 예산: 매수/매도 정지, 보유 홀딩"}]
        if self._window(ctx) and ctx.shares >= 1:
            why, x = self._ichi_exit(ctx)
            out.append({"signal": self.label + ("_ICHI_EXIT" if why else ("_ICHI_DATA_UNAVAILABLE" if why is None else "_ICHI_HOLD")),
                        **({} if x is None else {k: str(Decimal(v).quantize(CENT)) for k, v in x.items()})})
        return out

    def budget_status(self, snap):
        """아침 리포트 한 줄: 1주 가격(매도1호가 x 환율) vs 매수 예산. 1주도 못 사면 [예산 부족] + 정지·홀딩 안내."""
        b = dec(self.params.get("pause_budget_krw", self.params.get("a_budget_krw", "450000")), "BUDGET")
        fx = dec(self.params.get("fx_krw_per_usd", "1400"), "FX")
        if snap.ask is None or snap.ask <= 0:
            return None
        one, n, lim = snap.ask * fx, qqqm_affordable(snap.ask, self.params), (b / fx).quantize(CENT)
        if n is not None and n < 1:
            return (f"[예산 부족] {self.symbol} 1주 ${snap.ask:,.2f} x {fx:,.0f}원 = ₩{one:,.0f} > 예산 ₩{b:,.0f} -> 1주도 못 삼: "
                    f"롱/숏 매수·매도 정지, 보유 {self.symbol} 홀딩 (일목 전환선/구름 하단 이탈 시 전량 매도, ${lim} 이하로 내려오면 재개)")
        return f"[예산] {self.symbol} 1주 ₩{one:,.0f} <= 예산 ₩{b:,.0f} -> {n}주 매수 가능 (1주가 ${lim} 를 넘으면 정지·홀딩)"

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        base = super().sell_status(shares, avg_cost, sold_this_cycle, sell_enabled)
        return base + f" ({self.signal_symbol} 1주가 예산을 넘으면 정지·홀딩, 일목 전환선/구름 하단 이탈 시 전량 매도)"
