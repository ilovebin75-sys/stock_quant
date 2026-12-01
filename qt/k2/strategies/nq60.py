"""[k2 2026-11-29] NQ60 전략 — 나스닥100 시가총액 상위 60(그날 다른 k2 전략이 쓰는 종목 제외) 종목마다 하나씩 (nq60_<종목>).
  상위 60 목록은 nq60_scan.py 가 매일 새로 받고, 새로 들어온 종목은 설정에 nq60_<종목> 을 자동으로 추가한다.
순수 규칙. 브로커/DB/전송/안전검사는 qt.core 가 담당한다. 백테스트: qt/bt/bt_nq60.py (ADD_K=0.5, STOP_K=3.0, 시장 필터 없음).

진입(E): 전날(D) 종가가 EMA20 을 아래->위로 돌파 마감 (qt/k2/nq60_scan.py 가 장 시작 전 후보 파일을 만든다).
  D+1 장 마감 30분 전~10분 전 현재가(호가 중간값)를 오늘 종가로 보고 계산한 EMA20 위 그리고 EMA55 위이면 1차 매수
  LOC @ 매도호가 x 1.10, 수량 = unit_krw(50만원) / (매도호가 x 환율) 내림. 1주 > max_price_krw(50만원) 종목은 매수 없음.
  하루 신규 진입은 그룹(nq60) 전체에서 group_max_entries(2)건까지. 설정 순서 = 시가총액 순서라 큰 종목부터 들어간다.
N: 차수마다 그 매수 시점 기준 직전 20일 '|전일 대비 종가 변화|' 평균. 1차는 그날(매수가를 그날 종가로), 2~4차는 전날 종가까지.
추가(U2~U4): 직전 차수 매수가 + add_k(0.5) x N(직전 차수 N) 이상이면 장중 지정가 매수 @ 매도호가 x 1.01, 같은 50만원, 4차까지.
  한 차수라도 손절된 포지션은 추가 매수 없음. 열린 매수 주문이 있으면 다음 차수를 내지 않는다.
손절(L1~L4): 차수마다 그 매수가 - stop_k(3) x N(그 차수 N) 이하로 매수호가가 내려오면 그 차수 수량만 지정가 매도 @ 매수호가 x 0.97.
청산(X): 1차 매수 다음 거래일부터, 장 마감 30분 전~10분 전 현재가 < EMA10 이면 남은 전량 지정가 매도 @ 매수호가 x 0.97.
가격 자료: 엔진이 넣어 주는 일봉 완결 봉(ctx.trend['closes']) + 분할 자동 보정. 장중 손절·추가는 러너 실행(5분)마다 확인.
앱에서 직접 사고팔아도 장부에 자동 반영된다(auto_rebase 켜짐, 2026-12-01). 재설정 뒤에는 보유 전체를 한 차수(키움 평단, 그날 N)로 합쳐 이어 간다."""
import json
from datetime import datetime
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path

from .close_window import in_close_window
from ...core.common import CENT, Blocked, dec, hhmm
from ...core.indicators import _split_adjust
from ...core.types import OrderPlan
from ...strategies.base import BaseStrategy

SENT = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")
OPEN = ("ACKED", "PARTIAL", "UNKNOWN", "RESERVED")


def ema_last(vals, n):
    a, e = Decimal(2) / (n + 1), vals[0]
    for v in vals[1:]:
        e = a * v + (1 - a) * e
    return e


def n_of(closes):
    """마지막 21개 종가 -> 20개 일간 변화 절대값 평균."""
    c = closes[-21:]
    if len(c) < 21:
        return None
    return sum(abs(c[i] - c[i - 1]) for i in range(1, 21)) / 20


def scan_path(params, day):
    d = Path(str(params.get("scan_dir", "~/stock_quant/qt_state_k2/nq60"))).expanduser()
    return d / f"scan_{day}.json"


def read_scan(params, day):
    p = scan_path(params, day)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except ValueError:
        return None


def order_ids(ids, cfg, ny):
    """러너 실행 순서: NQ60 전략은 오늘 후보 파일의 시가총액 순위대로(하루 2종목 제한이 큰 종목부터 적용되도록),
    다른 전략은 원래 순서 그대로 앞에 둔다. 후보 파일이 없으면 설정 순서."""
    st = cfg.get("strategies", {})
    grp = [k for k in ids if st.get(k, {}).get("group") == "nq60"]
    if not grp:
        return list(ids)
    rest = [k for k in ids if k not in grp]
    scan = read_scan(st[grp[0]].get("params", {}), ny.strftime("%Y%m%d")) or {}
    rank = {s: i for i, s in enumerate(scan.get("universe") or [])}
    grp.sort(key=lambda k: rank.get(str(st[k].get("symbol", "")).upper(), 10 ** 6))
    return rest + grp


class Strategy(BaseStrategy):
    cycle_len = 100000                       # 회차 개념 없음
    trend_pages = 3
    label = "NQ60"

    def _p(self, key, default=None):
        return self.params.get(key, default)

    def _d(self, key, default):
        return dec(self._p(key, default), key.upper())

    # ---- 엔진 훅: 보유·열린 주문·오늘 후보가 아니면 브로커 조회 없이 건너뛴다 ----
    def stop_file(self):
        return Path(str(self._p("stop_file", "~/stock_quant/STOP_nq60"))).expanduser()

    def idle_reason(self, ny, session, shares, rows):
        if self.stop_file().exists():                     # [2026-12-01] NQ60 만 긴급정지: 신규·추가·손절·청산 주문 모두 없음 (다른 k2 전략은 그대로)
            return "NQ60_STOP_FILE"
        if shares > 0 or any(it["state"] in OPEN for it in rows):
            return None
        day = ny.strftime("%Y%m%d")
        scan = read_scan(self.params, day)
        if scan is None:
            return "NQ60_NO_SCAN_FILE"
        uni = scan.get("universe")
        if uni is not None and self.symbol not in uni:
            return "NQ60_NOT_IN_UNIVERSE"                 # 오늘 상위 60(다른 k2 전략 종목 제외)에 없음
        if self.symbol not in (scan.get("setups") or []):
            return "NQ60_NOT_CANDIDATE"
        if not in_close_window(type("C", (), {"now_ny": ny, "session_close": session["close"]})(), self.params):
            return "NQ60_CANDIDATE_WAIT_WINDOW"
        return None

    def wants_trend(self, ctx):
        return True

    # ---- 자료 ----
    def _closes(self, ctx):
        """완결 일봉 종가(오래된 순, 분할 보정) [(YYYYMMDD, Decimal)]. 오늘 봉은 없다."""
        t = (ctx.trend or {}).get("closes")
        if not t or len(t) < 60:
            raise Blocked("NQ60_TREND_UNAVAILABLE")
        days = [d for d, _ in t]
        vals = _split_adjust([Decimal(str(c)) for _, c in t])
        if days[-1] >= ctx.now_ny.strftime("%Y%m%d"):
            raise Blocked("NQ60_TREND_INCLUDES_TODAY")
        return list(zip(days, vals))

    def _mid(self, ctx):
        if ctx.ask is None or ctx.bid is None or ctx.ask <= 0 or ctx.bid <= 0:
            raise Blocked("NQ60_QUOTE_UNAVAILABLE")
        return (ctx.ask + ctx.bid) / 2

    def _qty(self, price):
        unit = self._d("unit_krw", "500000"); fx = self._d("fx_krw_per_usd", "1400")
        if not (Decimal("10000") <= unit <= Decimal("10000000")) or not (Decimal("500") <= fx <= Decimal("3000")):
            raise Blocked("NQ60_BUDGET_INVALID")
        if price <= 0:
            return 0
        return min(1000, int((unit / (price * fx)).to_integral_value(rounding=ROUND_FLOOR)))

    def _too_expensive(self, price):
        return price * self._d("fx_krw_per_usd", "1400") > self._d("max_price_krw", "500000")

    # ---- 차수 장부 (이 전략 저널에서 다시 만든다) ----
    def _apply(self, rows, closes, units, stopped, first_day, reset_on_flat=True):
        """체결 행을 차수 장부에 순서대로 반영. reset_on_flat: 행만으로 보유가 0주가 되면 그 뒤부터 새 포지션."""
        if reset_on_flat:
            seg, held = [], sum(u["qty"] for u in units.values())
            for r in rows:
                seg.append(r)
                q = r["filled_qty"] or 0
                held += q if r["side"] == "BUY" else -q
                if held <= 0 and q:
                    seg, held, units, stopped, first_day = [], 0, {}, False, None
            rows = seg
        open_buy = False
        for r in rows:
            s, q = r["slot"], r["filled_qty"] or 0
            if r["side"] == "BUY":
                if r["state"] in ("ACKED", "PARTIAL", "UNKNOWN", "RESERVED"):
                    open_buy = True
                if not q:
                    continue
                k = 1 if s == "E" else int(s[1:])
                if r["fill_price"] is None:
                    raise Blocked("NQ60_FILL_PRICE_MISSING_" + r["intent_key"])
                px = dec(r["fill_price"], "FILL_PRICE")
                prev = [c for d, c in closes if d < r["trading_day"]]
                n = n_of(prev + [px]) if k == 1 else n_of(prev)
                if n is None or n <= 0:
                    raise Blocked("NQ60_N_UNAVAILABLE")
                if k in units:                           # 같은 차수 재매수(이전 체결분과 합침)
                    u = units[k]; tot = u["qty"] + q
                    u.update(px=(u["px"] * u["qty"] + px * q) / tot, qty=tot)
                else:
                    units[k] = {"qty": q, "px": px, "n": n, "day": r["trading_day"]}
                first_day = first_day or r["trading_day"]
            else:
                if r["state"] in SENT and s.startswith("L"):
                    stopped = True
                if not q:
                    continue
                k = int(s[1:]) if s.startswith("L") and s[1:].isdigit() else None
                if k in units:                           # 그 차수 손절
                    take = min(q, units[k]["qty"]); units[k]["qty"] -= take; q -= take
                    if units[k]["qty"] == 0:
                        del units[k]
                for k2 in sorted(units, reverse=True):   # X(청산)·남는 수량: 차수 높은 쪽부터 뺀다
                    if q == 0:
                        break
                    take = min(q, units[k2]["qty"]); units[k2]["qty"] -= take; q -= take
                    if units[k2]["qty"] == 0:
                        del units[k2]
        return units, stopped, first_day, open_buy

    def units(self, ctx, closes):
        """차수 장부. 앱 직접 매매로 장부가 재설정(rebase)됐으면 그 시점 보유 전체를 한 차수로 합쳐(키움 평단, 그날 기준 N)
        이어 가고, 마지막에 장부 수량과 다르면 차수 높은 쪽에서 빼거나 마지막 차수에 더해 맞춘다 (멈추지 않음)."""
        rows = sorted((dict(r) for r in ctx.history_rows), key=lambda r: (r["created_utc"], r["intent_key"]))
        rb = getattr(ctx, "last_rebase", None)
        cvals = [c for _, c in closes]
        if rb:
            pre = [r for r in rows if r["created_utc"] <= rb["created_utc"]]
            post = [r for r in rows if r["created_utc"] > rb["created_utc"]]
            pu, stopped, first_day, _ = self._apply(pre, closes, {}, False, None)
            units = {}
            if int(rb["shares"]) > 0:
                k = max([1] + list(pu))
                n = n_of([c for d, c in closes if d < rb["trading_day"]]) or n_of(cvals)
                if not n or n <= 0:
                    raise Blocked("NQ60_N_UNAVAILABLE")
                units[k] = {"qty": int(rb["shares"]), "px": dec(rb["avg_cost"], "REBASE_AVG"), "n": n, "day": rb["trading_day"]}
                first_day = first_day or rb["trading_day"]
            else:
                stopped, first_day = False, None
            units, stopped, first_day, open_buy = self._apply(post, closes, units, stopped, first_day)
        else:
            units, stopped, first_day, open_buy = self._apply(rows, closes, {}, False, None)
        diff = ctx.shares - sum(u["qty"] for u in units.values())
        if diff < 0:                                     # 장부가 더 적음(앱 매도 등): 차수 높은 쪽부터 뺀다
            q = -diff
            for k in sorted(units, reverse=True):
                take = min(q, units[k]["qty"]); units[k]["qty"] -= take; q -= take
                if units[k]["qty"] == 0:
                    del units[k]
                if q == 0:
                    break
        elif diff > 0:                                   # 장부가 더 많음(앱 매수 등): 마지막 차수에 더한다
            if units:
                units[max(units)]["qty"] += diff
            else:
                n = n_of(cvals)
                if not n or n <= 0:
                    raise Blocked("NQ60_N_UNAVAILABLE")
                units[1] = {"qty": diff, "px": ctx.avg_cost if ctx.avg_cost > 0 else cvals[-1], "n": n, "day": "00000000"}
                first_day = first_day or "00000000"
        top = max(units) if units else 0
        return {"units": units, "stopped": stopped, "open_buy": open_buy, "first_day": first_day, "top": top}

    # ---- 주문 계획 ----
    def plan_orders(self, ctx):
        if self.stop_file().exists():                     # 실행 도중 정지 파일이 생긴 경우도 주문 없음
            return []
        today = ctx.now_ny.strftime("%Y%m%d")
        if "X" in ctx.existing_slots_today:
            return []
        closes = self._closes(ctx)
        cvals = [c for _, c in closes]
        mid = self._mid(ctx)
        window = in_close_window(ctx, self.params)
        st = self.units(ctx, closes)
        u = st["units"]
        plans = []
        sell_x = (self._d("sell_multiplier", "0.97"))
        if ctx.shares >= 1:
            # 청산(X): 매수 다음 거래일부터, 마감 30분 전 현재가 < EMA10
            if window and st["first_day"] and st["first_day"] < today and mid < ema_last(cvals + [mid], int(self._p("exit_ema", 10))):
                px = (ctx.bid * sell_x).quantize(CENT, rounding=ROUND_HALF_UP)
                return [OrderPlan("X", "SELL", ctx.shares, "LIMIT", px, f"EMA10 이탈 전량 청산 (현재가 {mid:.2f})")]
            # 손절(L): 차수별 매수가 - 3N
            stop_k = self._d("stop_k", "3")
            for k in sorted(u, reverse=True):
                stop = u[k]["px"] - stop_k * u[k]["n"]
                if ctx.bid <= stop and f"L{k}" not in ctx.existing_slots_today:
                    px = (ctx.bid * sell_x).quantize(CENT, rounding=ROUND_HALF_UP)
                    plans.append(OrderPlan(f"L{k}", "SELL", u[k]["qty"], "LIMIT", px,
                                           f"{k}차 손절: 매수가 {u[k]['px']:.2f} - {stop_k}N({u[k]['n']:.2f}) = {stop:.2f}"))
            if plans:
                return plans
            # 추가(U): 직전 차수 매수가 + 0.5N
            nxt = st["top"] + 1
            if (not st["stopped"] and not st["open_buy"] and st["top"] >= 1 and nxt <= int(self._p("max_units", 4))
                    and f"U{nxt}" not in ctx.existing_slots_today and ctx.now_ny.time() >= hhmm(self._p("add_start_ny", "09:35"))):
                last = u[st["top"]]
                trig = last["px"] + self._d("add_k", "0.5") * last["n"]
                if ctx.ask >= trig and not self._too_expensive(ctx.ask):
                    px = (ctx.ask * self._d("add_buy_multiplier", "1.01")).quantize(CENT, rounding=ROUND_HALF_UP)
                    q = self._qty(ctx.ask)
                    n_new = n_of(cvals)
                    if q >= 1 and n_new:
                        plans.append(OrderPlan(f"U{nxt}", "BUY", q, "LIMIT", px,
                                               f"{nxt}차 추가: 매도호가 {ctx.ask} >= {trig:.2f}, 손절 {ctx.ask - self._d('stop_k', '3') * n_new:.2f}"))
            return plans
        # 진입(E)
        if not window or st["open_buy"] or "E" in ctx.existing_slots_today:
            return []
        if ctx.group_entries_today >= int(self._p("group_max_entries", 2)):
            return []
        if len(cvals) < 3 or not (cvals[-1] > ema_last(cvals, 20) and cvals[-2] <= ema_last(cvals[:-1], 20)):
            return []                                    # 전날 EMA20 돌파 마감이 아님
        series = cvals + [mid]
        if not (mid > ema_last(series, 20) and mid > ema_last(series, int(self._p("trend_ema", 55)))):
            return []
        if self._too_expensive(ctx.ask):
            return []
        q = self._qty(ctx.ask)
        n = n_of(series)
        if q < 1 or not n:
            return []
        px = (ctx.ask * self._d("a_ref_multiplier", "1.10")).quantize(CENT, rounding=ROUND_HALF_UP)
        return [OrderPlan("E", "BUY", q, "LOC", px,
                          f"1차 진입: 현재가 {mid:.2f} > EMA20·EMA55, N={n:.2f}, 손절 {mid - self._d('stop_k', '3') * n:.2f}, 2차 {mid + self._d('add_k', '0.5') * n:.2f}")]

    def sell_signals(self, ctx):
        return []

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        return None
