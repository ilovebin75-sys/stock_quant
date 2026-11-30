"""SCHD 전략 (순수 규칙). 브로커/DB/전송/안전검사는 qt.core 가 담당한다.

'종가 기준' MACD(12,26) 와 시그널(9) 비교로 두 구간을 나눈다.
  - 골든크로스 구간: MACD >  시그널  → 회차별 수량 8, 4, 2, 1, 5~8회차 1주, 9회차부터 0주 = 매수 금지 (golden_qty / golden_tail_qty)
  - 데드크로스 구간: MACD <= 시그널  → 회차별 수량 1, 2, 4, 8, 이후 회차는 0주 = 매수 금지 (dead_qty / dead_tail_qty)
  - 0선 필터 (데드크로스 구간만): 종가일에 일봉 MACD < 0 또는 주봉 MACD < 0 이면 (dead_zero_filter / dead_zero_mode)
      dead_zero_mode "add"    : 회차 수량 + 1주 (기본: 1->2, 2->3, 4->5, 8->9, 5회차~ 0->1)
      dead_zero_mode "floor"  : 최소 1주 보장 (1,2,4,8 은 그대로, 5회차~ 0주 대신 1주)
      dead_zero_mode "replace": 0선 아래인 날은 회차 수량 대신 무조건 1주
    주봉 MACD = 주(월~금) 마지막 종가로 만든 MACD(12,26). 진행 중인 주는 그날 종가를 그 주 종가로 본다(그 시점 HTS 와 같음)

하루 1회, 전날 종가 신호를 보고 오늘 시초가에 매수한다 (슬롯 'O').
회차 규칙 (시작 회차 0):
  - 시작: history_start 이후, 데드크로스 상태(MACD <= 시그널)에서 처음 골든크로스(MACD > 시그널)가 난 날 종가에 1회차
          (params.start_on: "golden_cross"(기본) | "dead_cross" | "any_cross")
  - 크로스가 바뀐 날 종가: 회차 = 1 (새 구간의 1회차, 이전 회차는 이어지지 않음)
  - 같은 구간이 이어진 날 종가: 회차 + 1
  - 다음 날 시초가에 '그 회차의 수량' 매수 주문. 체결되면 회차 확정, 체결 안 되면(미전송/스킵/미체결 포함) 회차 - 1
  - 수량 0주인 회차는 주문이 없으므로 차감하지 않는다 (다음 크로스까지 매수 금지 유지)
회차는 저장하지 않고, 매일 일봉(MACD) + 저널(실제 체결)로 처음부터 다시 계산한다 → 재시작/누락에도 같은 결과.
시초가 매수 = 장 시작 직후(o_start_ny~o_end_ny) 지정가 @ 매도1호가 x o_ref_multiplier (즉시 체결되는 지정가).
매도 (청산 규칙, params.exit_enabled 기본 켜짐 / 실주문은 설정 sell_enabled 가 켜져 있을 때만):
  - 폐장 30분 전(기본 15:30~15:50 NY, 조기폐장일은 같이 앞당김) 현재가(호가 중간값)를 오늘 종가로 보고
    EMA(20) > EMA(60) 이면서 현재가 < EMA(20) 이면 보유 전량 매도 (슬롯 'X', 지정가 bid x 0.97 = 즉시 체결용)
  - 매도가 체결되면 회차를 0 으로 되돌리고, 그 이후(매도 다음 거래일부터) 처음 나오는 골든크로스 또는 데드크로스 종가에
    1회차로 다시 시작한다 (그 구간 표의 1회차 수량을 다음날 시초가에 매수)
"""
from decimal import Decimal, ROUND_HALF_UP

from ..core.common import CENT, Blocked, dec, hhmm
from ..core.types import OrderPlan
from .base import BaseStrategy

SLOT = "O"
DEFAULT_GOLDEN = [8, 4, 2, 1, 1, 1, 1, 1]
DEFAULT_GOLDEN_TAIL = 0               # 골든크로스 구간 9회차~: 매수 금지
DEFAULT_DEAD = [1, 2, 4, 8]
DEFAULT_DEAD_TAIL = 0                 # 데드크로스 구간 5회차~: 매수 금지 (0선 필터 예외)
ZERO_FILTERS = ("daily_or_weekly", "daily", "weekly", "off")
ZERO_MODES = ("add", "floor", "replace")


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


def macd_flags(closes, fast=12, slow=26, signal=9):
    """종가 리스트 -> [(macd, signal, golden)] (golden = macd > signal, 아니면 데드크로스 구간)."""
    ef, es = ema_series(closes, fast), ema_series(closes, slow)
    macd = [a - b for a, b in zip(ef, es)]
    sig = ema_series(macd, signal)
    return [(m, s, m > s) for m, s in zip(macd, sig)]


def weekly_macd_by_day(days, closes, fast=12, slow=26):
    """각 일봉 날짜 시점의 주봉 MACD(EMA fast - EMA slow) 값. 완결된 주는 그 주 마지막 종가,
    진행 중인 주는 그날 종가를 사용 (미래 데이터 없음)."""
    from datetime import datetime
    af, aslow = Decimal(2) / (fast + 1), Decimal(2) / (slow + 1)
    ef = es = None                       # 완결된 주까지의 EMA
    cur_week, cur_close, out = None, None, []
    for d, c in zip(days, closes):
        wk = datetime.strptime(d, "%Y%m%d").isocalendar()[:2]
        if cur_week is not None and wk != cur_week:          # 지난주 확정
            ef = cur_close if ef is None else af * cur_close + (1 - af) * ef
            es = cur_close if es is None else aslow * cur_close + (1 - aslow) * es
        cur_week, cur_close = wk, c
        pf = c if ef is None else af * c + (1 - af) * ef
        ps = c if es is None else aslow * c + (1 - aslow) * es
        out.append(pf - ps)
    return out


def zero_flags(days, closes, flags, mode="daily_or_weekly", fast=12, slow=26):
    """각 날짜 종가 기준 '0선 아래' 여부 (일봉 MACD < 0 / 주봉 MACD < 0)."""
    if mode == "off":
        return [False] * len(days)
    daily = [f[0] < 0 for f in flags]
    if mode == "daily":
        return daily
    weekly = [w < 0 for w in weekly_macd_by_day(days, closes, fast, slow)]
    if mode == "weekly":
        return weekly
    return [a or b for a, b in zip(daily, weekly)]


def qty_for(golden, n, golden_qty=DEFAULT_GOLDEN, dead_qty=DEFAULT_DEAD,
            golden_tail=DEFAULT_GOLDEN_TAIL, dead_tail=DEFAULT_DEAD_TAIL):
    if n < 1:
        return 0
    table = golden_qty if golden else dead_qty
    if n <= len(table):
        return table[n - 1]
    return golden_tail if golden else dead_tail              # 표 이후 회차


def replay(days, flags, history_start, filled, golden_qty=DEFAULT_GOLDEN, dead_qty=DEFAULT_DEAD,
           start_on="golden_cross", golden_tail=DEFAULT_GOLDEN_TAIL, dead_tail=DEFAULT_DEAD_TAIL,
           below_zero=None, zero_mode="add", sell_days=()):
    """일봉을 처음부터 따라가며 회차를 계산한다.
    days: 완결 봉 날짜(YYYYMMDD, 오래된 순), flags: macd_flags 결과(같은 길이)
    filled(day) -> bool: 그날 시초가 매수가 체결됐는지
    below_zero: zero_flags 결과(같은 길이) 또는 None. 데드크로스 구간에서 True 인 날은 다음날 1주 (zero_mode)
    반환: 마지막 완결 봉 종가 기준 상태 {started, golden, n, next_qty, start_day, regime_day, log}
    """
    started, golden, n, pending, start_day, regime_day = False, None, 0, 0, None, None
    log, last_sell = [], None
    for i, d in enumerate(days):
        if d < history_start:
            continue
        if pending > 0:                                    # 오늘 시초가 주문 결과 반영 (먼저)
            if filled(d):
                log.append((d, "FILL", n, pending))
            else:
                n -= 1
                log.append((d, "MISS", n, pending))
            pending = 0
        if d in sell_days:                                 # 이 날 전량 매도 체결: 회차 0, 이후 처음 나오는 크로스(골든/데드)부터 다시 시작
            started, golden, n, pending, start_day, regime_day = False, None, 0, 0, None, None
            start_on, last_sell = "any_cross", d
            log.append((d, "SELL_RESET", 0, 0))
            continue
        g = flags[i][2]
        prev = flags[i - 1][2] if i > 0 else None
        if not started:
            up = prev is False and g is True               # 데드 -> 골든
            down = prev is True and g is False             # 골든 -> 데드
            if (start_on == "golden_cross" and up) or (start_on == "dead_cross" and down) or \
                    (start_on == "any_cross" and (up or down)):
                started, golden, n, start_day, regime_day = True, g, 1, d, d
        elif g != golden:
            golden, n, regime_day = g, 1, d                # 크로스 전환 -> 새 1회차
        else:
            n += 1                                         # 같은 구간 유지 -> +1
        if started:
            pending = qty_for(golden, n, golden_qty, dead_qty, golden_tail, dead_tail)
            ev = "CLOSE_GOLDEN" if golden else "CLOSE_DEAD"
            if not golden and below_zero is not None and below_zero[i]:
                pending = pending + 1 if zero_mode == "add" else (max(pending, 1) if zero_mode == "floor" else 1)
                ev = "CLOSE_DEAD_ZERO"                     # 데드크로스 + 0선 아래
            log.append((d, ev, n, pending))
    return {"started": started, "golden": golden, "n": n, "next_qty": pending,
            "start_day": start_day, "regime_day": regime_day, "log": log, "last_sell": last_sell}


def journal_filled(rows, slot=SLOT):
    """저널 행 -> filled(day) 함수 (그날 슬롯 O 매수가 1주라도 체결됐으면 True)."""
    days = {it["trading_day"] for it in rows
            if it.get("slot") == slot and it.get("side") == "BUY" and (it.get("filled_qty") or 0) > 0}
    return lambda d: d in days


def journal_sell_days(rows, slot="X"):
    """저널 행 -> 청산 매도(슬롯 X)가 1주라도 체결된 날짜 집합."""
    return {it["trading_day"] for it in rows
            if it.get("slot") == slot and it.get("side") == "SELL" and (it.get("filled_qty") or 0) > 0}


# ---------------------------------------------------------------------------------------------
# 전략
# ---------------------------------------------------------------------------------------------
class Strategy(BaseStrategy):
    cycle_len = 250                     # 엔진의 40일 사이클은 쓰지 않음 (회차는 MACD 구간으로 따로 계산)

    def _p(self, key, default=None):
        return self.params.get(key, default)

    def _table(self, key, default):
        t = self._p(key, default)
        if not isinstance(t, list) or not t or any(isinstance(q, bool) or not isinstance(q, int) or not 0 <= q <= 100 for q in t):
            raise Blocked(f"{key.upper()}_INVALID")          # 0~100 정수 리스트만 (설정 오타 방지)
        return t

    def _tail(self, key, default):
        q = self._p(key, default)
        if isinstance(q, bool) or not isinstance(q, int) or not 0 <= q <= 100:
            raise Blocked(f"{key.upper()}_INVALID")
        return q

    def _window(self, ctx):
        t = ctx.now_ny.time()
        return hhmm(self._p("o_start_ny", "09:30")) <= t < hhmm(self._p("o_end_ny", "09:45"))

    def _exit_on(self):
        return self._p("exit_enabled", True) is not False

    def _exit_n(self, key, default):
        v = self._p(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or not 2 <= v <= 250:
            raise Blocked(f"{key.upper()}_INVALID")
        return v

    def _sell_window(self, ctx):
        return self.in_entry_window(ctx)                     # 폐장 30분 전 ~ 10분 전 (조기폐장일은 같이 앞당김)

    def _exit_time(self, ctx):
        return (self._exit_on() and ctx.shares >= 1 and self._sell_window(ctx)
                and "X" not in ctx.existing_slots_today)

    def wants_trend(self, ctx):
        if self._window(ctx) and SLOT not in ctx.existing_slots_today:
            return True
        return self._exit_time(ctx)

    def exit_check(self, ctx):
        """청산 조건 계산 (주문 아님). 데이터 부족이면 None. 현재가(호가 중간값)를 오늘 종가로 보고 EMA 를 구한다."""
        tr = ctx.trend or {}
        closes = tr.get("closes")
        fast, slow = self._exit_n("exit_ema_fast", 20), self._exit_n("exit_ema_slow", 60)
        if not closes or len(closes) < slow + 1:
            return None
        today = ctx.now_ny.strftime("%Y%m%d")
        if closes[-1][0] >= today:
            raise Blocked("SCHD_TREND_INCLUDES_TODAY")
        mid = (ctx.ask + ctx.bid) / 2
        if mid <= 0:
            return None
        series = [c for _, c in closes] + [mid]
        f, sl = ema_series(series, fast)[-1], ema_series(series, slow)[-1]
        return {"ema_fast": f, "ema_slow": sl, "price": mid, "fast_n": fast, "slow_n": slow,
                "trigger": bool(f > sl and mid < f)}

    def state(self, ctx):
        """오늘 기준 회차 상태. 데이터가 없으면 None."""
        tr = ctx.trend or {}
        closes = tr.get("closes")
        if not closes or len(closes) < 60:
            return None
        days = [d for d, _ in closes]
        today = ctx.now_ny.strftime("%Y%m%d")
        if days[-1] >= today:
            raise Blocked("SCHD_TREND_INCLUDES_TODAY")
        flags = macd_flags([c for _, c in closes],
                           int(self._p("macd_fast", 12)), int(self._p("macd_slow", 26)), int(self._p("macd_signal", 9)))
        start, start_on = self.history_start, self._p("start_on", "golden_cross")
        if start_on not in ("golden_cross", "dead_cross", "any_cross"):
            raise Blocked("SCHD_START_ON_INVALID")
        long_run = days[0] > start
        if long_run:
            # 일봉이 history_start 까지 닿지 않음(운용 기간이 길어짐): 이미 시작된 것으로 보고,
            # 데이터 안의 첫 크로스부터 계산한다 (크로스가 회차를 1로 리셋하므로 그 이전 기록은 영향 없음)
            start, start_on = days[0], "any_cross"
        zf, zm = self._p("dead_zero_filter", "daily_or_weekly"), self._p("dead_zero_mode", "add")
        if zf not in ZERO_FILTERS or zm not in ZERO_MODES:
            raise Blocked("SCHD_ZERO_FILTER_INVALID")
        cl = [c for _, c in closes]
        bz = zero_flags(days, cl, flags, zf, int(self._p("macd_fast", 12)), int(self._p("macd_slow", 26)))
        st = replay(days, flags, start, journal_filled(ctx.history_rows),
                    self._table("golden_qty", DEFAULT_GOLDEN), self._table("dead_qty", DEFAULT_DEAD), start_on,
                    self._tail("golden_tail_qty", DEFAULT_GOLDEN_TAIL), self._tail("dead_tail_qty", DEFAULT_DEAD_TAIL),
                    bz, zm, journal_sell_days(ctx.history_rows) if self._exit_on() else ())
        st["below_zero"] = bz[-1]
        if long_run and not st["started"] and not st["last_sell"]:
            raise Blocked("SCHD_NO_CROSS_IN_DATA")               # 데이터 전체에 크로스가 없으면 회차를 믿을 수 없음
        st.update(macd=flags[-1][0], signal=flags[-1][1], last_day=days[-1])
        return st

    def plan_orders(self, ctx):
        if self._exit_time(ctx):
            ex = self.exit_check(ctx)
            if ex is None or not ex["trigger"]:
                return []
            px = (ctx.bid * dec(self._p("exit_sell_multiplier", "0.97"), "EXIT_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
            if px <= 0:
                raise Blocked("EXIT_SELL_PRICE_NONPOSITIVE")
            return [OrderPlan("X", "SELL", ctx.shares, "LIMIT", px,
                              f"청산 전량 매도: EMA{ex['fast_n']}>EMA{ex['slow_n']} 이고 현재가 {ex['price']:.2f} < EMA{ex['fast_n']} {ex['ema_fast']:.2f} (bid*{self._p('exit_sell_multiplier', '0.97')})")]
        if not self._window(ctx) or SLOT in ctx.existing_slots_today:
            return []
        st = self.state(ctx)
        if st is None or not st["started"] or st["next_qty"] < 1:
            return []
        price = (ctx.ask * dec(self._p("o_ref_multiplier", "1.03"), "O_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
        name = "골든크로스" if st["golden"] else ("데드크로스(0선 아래)" if st["below_zero"] else "데드크로스")
        return [OrderPlan(SLOT, "BUY", st["next_qty"], "LIMIT", price,
                          f"{name} {st['n']}회차 시초가 (ask*{self._p('o_ref_multiplier', '1.03')})")]

    def sell_signals(self, ctx):
        """정보성 신호 (주문 아님): 오늘 회차/구간/MACD, 폐장 전에는 청산 조건."""
        if self._exit_time(ctx):
            try:
                ex = self.exit_check(ctx)
            except Blocked as exc:
                return [{"signal": "SCHD_EXIT_BLOCKED", "reason": str(exc)}]
            if ex is None:
                return [{"signal": "SCHD_EXIT_DATA_UNAVAILABLE", "note": "일봉 부족/조회 실패 -> 오늘 청산 판단 없음"}]
            return [{"signal": "SCHD_EXIT_TRIGGERED" if ex["trigger"] else "SCHD_EXIT_NOT_TRIGGERED",
                     "price": f"{ex['price']:.2f}", f"ema{ex['fast_n']}": f"{ex['ema_fast']:.2f}",
                     f"ema{ex['slow_n']}": f"{ex['ema_slow']:.2f}",
                     "action": "SELL_ALL" if ex["trigger"] else None}]
        if not self._window(ctx) or SLOT in ctx.existing_slots_today:
            return []
        try:
            st = self.state(ctx)
        except Blocked as exc:
            return [{"signal": "SCHD_STATE_BLOCKED", "reason": str(exc)}]
        if st is None:
            return [{"signal": "SCHD_TREND_DATA_UNAVAILABLE", "note": "일봉 조회 실패/부족 -> 오늘 주문 없음(회차 -1 처리됨)"}]
        if not st["started"]:
            if st.get("last_sell"):
                return [{"signal": "SCHD_WAIT_CROSS_AFTER_SELL", "sold_on": st["last_sell"], "macd": f"{st['macd']:.4f}",
                         "signal_line": f"{st['signal']:.4f}", "note": "청산 매도 후 회차 0 - 다음 골든/데드크로스가 나는 날부터 1회차"}]
            return [{"signal": "SCHD_WAIT_FIRST_GOLDEN_CROSS", "macd": f"{st['macd']:.4f}", "signal_line": f"{st['signal']:.4f}",
                     "note": "데드크로스 상태에서 처음 골든크로스(MACD > 시그널)가 나는 날을 기다리는 중 (회차 0)"}]
        return [{"signal": "SCHD_GOLDEN" if st["golden"] else "SCHD_DEAD", "round": st["n"], "qty_today": st["next_qty"],
                 "below_zero": st["below_zero"], "cross_since": st["regime_day"], "last_close_day": st["last_day"],
                 "macd": f"{st['macd']:.4f}", "signal_line": f"{st['signal']:.4f}"}]

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        if not self._exit_on():
            return "[매도] SCHD 청산 규칙 꺼짐 (exit_enabled=false) - 적립만 합니다"
        on = "켜짐" if sell_enabled else "꺼짐(설정 sell_enabled)"
        return (f"[매도] 폐장 30분 전 EMA{self._p('exit_ema_fast', 20)}>EMA{self._p('exit_ema_slow', 60)} 이고 현재가<EMA{self._p('exit_ema_fast', 20)} 이면 "
                f"전량 매도 -> 회차 0, 다음 크로스부터 재시작 (매도 {on})")

    def report_cycle_text(self, trend, rows, now_ny):
        """공통 일일 리포트(qt.report)의 [회차] 줄. 엔진의 40일 사이클 대신 MACD 회차를 보여 준다."""
        from types import SimpleNamespace
        try:
            st = self.state(SimpleNamespace(trend=trend, now_ny=now_ny, history_rows=rows))
        except Blocked as exc:
            return f"[회차] 계산 차단: {exc}"
        if st is None:
            return "[회차] 일봉 조회 실패 - 회차 계산 불가"
        if not st["started"] and st.get("last_sell"):
            return f"[회차] 0 - {st['last_sell']} 청산 매도 후 다음 골든/데드크로스 대기 ({st['last_day']} 종가 기준)"
        if not st["started"]:
            return f"[회차] 0 - 첫 골든크로스 대기 ({st['last_day']} 종가 기준)"
        name = "골든크로스" if st["golden"] else ("데드크로스(0선 아래)" if st["below_zero"] else "데드크로스")
        return (f"[회차] {name} {st['n']}회차 · 다음 시초가 {st['next_qty']}주 ({st['last_day']} 종가 기준,"
                f" 자세한 내용은 SCHD 아침 리포트)")
