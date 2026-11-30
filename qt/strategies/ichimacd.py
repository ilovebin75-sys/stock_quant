"""일목균형표 + MACD 추세추종 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.

역할 분담
  - 일목균형표 = '추세 필터(지금 상승 추세 안에 있나?)'
  - MACD      = '타이밍(모멘텀이 살아났나/꺾였나?)'
  둘 다 '완결된 일봉 종가' 기준으로 판단하고, 다음 거래일 장 시작 직후(o_start_ny~o_end_ny) 주문한다 (SCHD 와 같은 방식).

지표 (기본값)
  전환선(9)  = 최근 9봉 (최고가+최저가)/2
  기준선(26) = 최근 26봉 (최고가+최저가)/2
  선행스팬1  = (전환선+기준선)/2 를 26봉 앞으로, 선행스팬2 = 최근 52봉 (최고+최저)/2 를 26봉 앞으로
           -> 오늘의 구름 = 26봉 전에 계산된 선행스팬1/2 (미래 데이터 없음)
  후행스팬   = 오늘 종가 > 26봉 전 종가 이면 '후행스팬 양호'
  MACD(12,26,9): MACD > 시그널 = 골든 구간

매수 (슬롯 'O', 보유 0주일 때만): 아래 조건(entry_require)을 '모두' 만족한 종가 다음날 시초가에 매수
  macd_golden : MACD > 시그널
  above_cloud : 종가 > 구름 상단
  tk_bull     : 전환선 >= 기준선
  chikou      : 후행스팬 양호
  above_kijun : 종가 > 기준선
  macd_above_zero : MACD > 0 (선택)
  수량 = floor(budget_usd / 주문가). 주문가 = 매도1호가 x o_ref_multiplier (즉시 체결 지정가)
매도 (슬롯 'X', 보유 1주 이상일 때): exit_any 중 하나라도 해당되는 종가 다음날 시초가에 '전량' 매도
  below_cloud : 종가 < 구름 하단  (기본값. 백테스트상 수익/거래횟수 균형이 가장 좋았음)
  below_kijun : 종가 < 기준선     (더 빨리 빠짐: MDD 감소, 거래 증가)
  macd_dead   : MACD <= 시그널
  매도가 = 매수1호가 x x_ref_multiplier (기본 0.97, 즉시 체결 지정가)
선택: half_on (예 "macd_dead") - 그 조건이 처음 나온 다음날 보유의 절반 매도 (슬롯 'H', 진입 후 1회)
매도가 매수보다 우선한다 (같은 날 둘 다 계획되지 않음). 회차/사이클은 쓰지 않는다 (상태는 매일 일봉 + 보유 수량으로 다시 계산).
"""
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy

BUY_SLOT, SELL_SLOT, HALF_SLOT = "O", "X", "H"
ENTRY_KEYS = ("macd_golden", "above_cloud", "tk_bull", "chikou", "above_kijun", "macd_above_zero")
EXIT_KEYS = ("below_kijun", "below_cloud", "macd_dead")
DEFAULT_ENTRY = ["macd_golden", "above_cloud", "tk_bull", "chikou"]
DEFAULT_EXIT = ["below_cloud"]


# ---------------------------------------------------------------------------------------------
# 순수 계산 (백테스트와 공용)
# ---------------------------------------------------------------------------------------------
def ema_series(values, n):
    """pandas ewm(span=n, adjust=False) 와 같은 지수이동평균 시계열."""
    alpha = Decimal(2) / (n + 1)
    out, e = [], values[0]
    for i, v in enumerate(values):
        e = v if i == 0 else alpha * v + (1 - alpha) * e
        out.append(e)
    return out


def macd_series(closes, fast=12, slow=26, signal=9):
    ef, es = ema_series(closes, fast), ema_series(closes, slow)
    m = [a - b for a, b in zip(ef, es)]
    return m, ema_series(m, signal)


def _mid(highs, lows, i, n):
    if i < n - 1:
        return None
    return (max(highs[i - n + 1:i + 1]) + min(lows[i - n + 1:i + 1])) / 2


def ichimoku(highs, lows, closes, tenkan=9, kijun=26, span_b=52, shift=26):
    """일목균형표 시계열. 각 날짜 i: {tenkan, kijun, cloud_top, cloud_bottom, chikou_ok} (데이터 부족 시 해당 값 None)."""
    n = len(closes)
    tk = [_mid(highs, lows, i, tenkan) for i in range(n)]
    kj = [_mid(highs, lows, i, kijun) for i in range(n)]
    sa = [(a + b) / 2 if a is not None and b is not None else None for a, b in zip(tk, kj)]
    sb = [_mid(highs, lows, i, span_b) for i in range(n)]
    out = []
    for i in range(n):
        j = i - shift
        a = sa[j] if j >= 0 else None
        b = sb[j] if j >= 0 else None
        top = max(a, b) if a is not None and b is not None else None
        bot = min(a, b) if a is not None and b is not None else None
        out.append({"tenkan": tk[i], "kijun": kj[i], "cloud_top": top, "cloud_bottom": bot,
                    "chikou_ok": (closes[i] > closes[i - shift]) if i >= shift else None})
    return out


def conditions(highs, lows, closes, p=None):
    """날짜별 조건 dict 리스트. 지표가 아직 없는 날은 None."""
    p = p or {}
    m, s = macd_series(closes, int(p.get("macd_fast", 12)), int(p.get("macd_slow", 26)), int(p.get("macd_signal", 9)))
    ich = ichimoku(highs, lows, closes, int(p.get("tenkan", 9)), int(p.get("kijun", 26)),
                   int(p.get("span_b", 52)), int(p.get("shift", 26)))
    warm = int(p.get("span_b", 52)) + int(p.get("shift", 26)) - 1      # 구름이 처음 생기는 봉
    out = []
    for i, c in enumerate(closes):
        x = ich[i]
        if i < warm or x["cloud_top"] is None or x["chikou_ok"] is None:
            out.append(None)
            continue
        out.append({"macd": m[i], "signal": s[i], "close": c, **x,
                    "macd_golden": m[i] > s[i], "macd_dead": m[i] <= s[i], "macd_above_zero": m[i] > 0,
                    "above_cloud": c > x["cloud_top"], "below_cloud": c < x["cloud_bottom"],
                    "in_cloud": x["cloud_bottom"] <= c <= x["cloud_top"],
                    "tk_bull": x["tenkan"] >= x["kijun"], "chikou": x["chikou_ok"],
                    "above_kijun": c > x["kijun"], "below_kijun": c < x["kijun"]})
    return out


def entry_ok(cond, require=DEFAULT_ENTRY):
    return cond is not None and all(cond[k] for k in require)


def exit_hit(cond, exit_any=DEFAULT_EXIT):
    """해당된 매도 조건 이름 리스트 (없으면 빈 리스트). 지표가 없으면 빈 리스트(=매도 보류)."""
    return [] if cond is None else [k for k in exit_any if cond[k]]


def regime_text(cond):
    if cond is None:
        return "지표 부족"
    cloud = "구름 위" if cond["above_cloud"] else ("구름 아래" if cond["below_cloud"] else "구름 안")
    return f"{cloud} · {'MACD 골든' if cond['macd_golden'] else 'MACD 데드'} · {'전환>=기준' if cond['tk_bull'] else '전환<기준'}"


def half_sold_since_entry(rows):
    """마지막 매수 체결일 이후 절반 매도(H)가 체결된 적이 있는지 (저널 행 기준)."""
    last_buy = max((it["trading_day"] for it in rows if it.get("side") == "BUY" and (it.get("filled_qty") or 0) > 0), default="")
    return any(it.get("slot") == HALF_SLOT and it.get("side") == "SELL" and (it.get("filled_qty") or 0) > 0
               and it["trading_day"] >= last_buy for it in rows)


# ---------------------------------------------------------------------------------------------
# 전략
# ---------------------------------------------------------------------------------------------
class Strategy(BaseStrategy):
    cycle_len = 250                     # 엔진의 40일 사이클은 쓰지 않음

    def _p(self, key, default=None):
        return self.params.get(key, default)

    def _keys(self, key, default, allowed):
        v = self._p(key, default)
        if not isinstance(v, list) or any(k not in allowed for k in v) or (key == "entry_require" and not v):
            raise Blocked(f"{key.upper()}_INVALID")
        return v

    def _half_on(self):
        v = self._p("half_on")
        if v is not None and v not in EXIT_KEYS:
            raise Blocked("HALF_ON_INVALID")
        return v

    def _window(self, ctx):
        t = ctx.now_ny.time()
        return hhmm(self._p("o_start_ny", "09:30")) <= t < hhmm(self._p("o_end_ny", "09:45"))

    def _done_today(self, ctx):
        return bool({BUY_SLOT, SELL_SLOT, HALF_SLOT} & set(ctx.existing_slots_today))

    def wants_trend(self, ctx):
        return self._window(ctx) and not self._done_today(ctx)

    def state(self, ctx):
        """마지막 완결 봉 기준 조건. 데이터가 없거나 부족하면 None."""
        tr = ctx.trend or {}
        hlc = tr.get("hlc")
        if not hlc or len(hlc) < int(self._p("min_bars", 150)):     # MACD/구름이 안정되려면 충분한 봉이 필요
            return None
        if hlc[-1][0] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("ICHIMACD_TREND_INCLUDES_TODAY")
        hs, ls, cs = [x[1] for x in hlc], [x[2] for x in hlc], [x[3] for x in hlc]
        cond = conditions(hs, ls, cs, self.params)
        return {"cond": cond[-1], "prev": cond[-2] if len(cond) > 1 else None, "last_day": hlc[-1][0]}

    def plan_orders(self, ctx):
        if not self._window(ctx) or self._done_today(ctx):
            return []
        entry = self._keys("entry_require", DEFAULT_ENTRY, ENTRY_KEYS)
        exits = self._keys("exit_any", DEFAULT_EXIT, EXIT_KEYS)
        half_on = self._half_on()
        st = self.state(ctx)
        if st is None or st["cond"] is None:
            return []                                               # 지표 없음: 매수/매도 모두 보류
        c = st["cond"]
        if ctx.shares >= 1:
            hit = exit_hit(c, exits)
            sx = (ctx.bid * dec(self._p("x_ref_multiplier", "0.97"), "X_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if sx <= 0:
                raise Blocked("X_PRICE_NONPOSITIVE")
            if hit:
                return [OrderPlan(SELL_SLOT, "SELL", ctx.shares, "LIMIT", sx, "전량 매도: " + ",".join(hit))]
            if half_on and c[half_on] and not half_sold_since_entry(ctx.history_rows):
                q = ctx.shares // 2
                if q >= 1:
                    return [OrderPlan(HALF_SLOT, "SELL", q, "LIMIT", sx, f"절반 매도: {half_on}")]
            return []
        if not entry_ok(c, entry):
            return []
        price = (ctx.ask * dec(self._p("o_ref_multiplier", "1.03"), "O_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
        budget = dec(self._p("budget_usd", "0"), "BUDGET")
        qty = int((budget / price).to_integral_value(rounding=ROUND_FLOOR)) if price > 0 else 0
        mx = self._p("max_qty")
        if mx is not None:
            if isinstance(mx, bool) or not isinstance(mx, int) or mx < 1:
                raise Blocked("MAX_QTY_INVALID")
            qty = min(qty, mx)
        if qty < 1:
            return []
        return [OrderPlan(BUY_SLOT, "BUY", qty, "LIMIT", price, "매수: " + ",".join(entry))]

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님)."""
        if not self._window(ctx) or self._done_today(ctx):
            return []
        try:
            st = self.state(ctx)
        except Blocked as exc:
            return [{"signal": "ICHIMACD_STATE_BLOCKED", "reason": str(exc)}]
        if st is None or st["cond"] is None:
            return [{"signal": "ICHIMACD_TREND_DATA_UNAVAILABLE", "note": "일봉 조회 실패/부족 -> 오늘 주문 없음"}]
        c = st["cond"]
        return [{"signal": "ICHIMACD_STATE", "last_close_day": st["last_day"], "regime": regime_text(c),
                 "macd": f"{c['macd']:.4f}", "signal_line": f"{c['signal']:.4f}",
                 "kijun": f"{c['kijun']:.2f}", "cloud": f"{c['cloud_bottom']:.2f}~{c['cloud_top']:.2f}"}]

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        if not sell_enabled:
            return "[매도] 설정에서 매도가 꺼져 있어 청산 주문이 나가지 않습니다"
        return f"[매도] 종가가 {', '.join(self._p('exit_any', DEFAULT_EXIT))} 이면 다음날 시초가 전량 매도"
