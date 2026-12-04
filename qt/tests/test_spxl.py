"""SPXL 전략 테스트 (공통 엔진/안전검사는 test_core 에서 검증, 여기선 SPXL 규칙과 총 매입금액 한도)."""
import json
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from qt.core import journal
from qt.core.common import Blocked
from qt.core.engine import run_strategy
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, DAY, G, Base, FakeTransport, at
from qt.tests.test_qld import QIO, QSession

CFG = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]["spxl"]


def tsc(shares=0, avg="0", **over):
    params = {**CFG["params"], "first_qty": 8, "a_qty": 8, "b_qty": 8, **over.pop("params", {})}   # 규칙 테스트는 8주 기준(실제 템플릿은 2주)
    return {**CFG, "enabled": True, "initial_position": {"shares": shares, "avg_cost": avg}, "params": params, **over}


class TIO(QIO):
    """매입/평가 필드를 채운 가짜 키움 (원화 환산 포함)."""
    def __init__(self, book_krw=None, fx="1400", macd="up", uptrend=False, **kw):
        super().__init__(**kw)
        self.book_krw, self.fx, self.macd, self.uptrend = book_krw, fx, macd, uptrend

    def trend(self, strategy):
        t = super().trend(strategy)
        if t is None:
            return None
        t = dict(t)
        t["macd"], t["macd_signal"] = {"up": (Decimal("1"), Decimal("0")), "down": (Decimal("0"), Decimal("1")),
                                       None: (None, None)}[self.macd]
        t["ema20"], t["ema60"] = (Decimal("2"), Decimal("1")) if self.uptrend else (Decimal("1"), Decimal("2"))
        return t

    def snapshot(self, strategy, sc_):
        snap = super().snapshot(strategy, sc_)
        if self.book_krw is None:
            return snap
        return replace(snap, book_amount_krw=Decimal(self.book_krw), fx_krw_per_usd=Decimal(self.fx))


class WeekdaySession:
    """월~금을 거래일로 보는 가짜 달력 (휴장일 없음). info(ny, start) = start~ny 사이 거래일 수."""
    def info(self, ny, first):
        from datetime import date, timedelta
        d, f = ny.date(), date.fromisoformat(first)
        if d.weekday() > 4:
            return {"is_session": False, "n_sessions": 0}
        n, x = 0, f
        while x <= d:
            n += x.weekday() < 5
            x += timedelta(days=1)
        return {"is_session": True, "n_sessions": n}

    def next_session(self, day):
        from datetime import date, timedelta
        d = date.fromisoformat(day if "-" in day else f"{day[:4]}-{day[4:6]}-{day[6:]}") + timedelta(days=1)
        while d.weekday() > 4:
            d += timedelta(days=1)
        return d.isoformat()


class SpxlTests(Base):
    def go(self, s, io, now, n=1, live=False, tr=None):
        sess = QSession(n)
        rep = run_strategy(load_strategy("spxl", s), s, G, self.db, sess, io, now, live=live,
                           transport=tr or FakeTransport(), arm_token=ARM if live else None)
        return rep, sess

    def slots(self, rep):
        return {o["slot"]: o for o in rep["orders"]}

    def seed_sent_buy(self, day="20261105"):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="spxl", symbol="SPXL", trading_day=day,
                            plan=OrderPlan("A", "BUY", 8, "LOC", Decimal("115"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "CANCELLED", broker_order_no="000000001", expect=("UNKNOWN",))

    def tio(self, **kw):
        kw.setdefault("ask", "100.00"); kw.setdefault("last", "100.00"); kw.setdefault("cash", "100000")
        return TIO(**kw)

    # ---- 맨 처음 1회차: MACD 골든크로스 이후 + RSI 50~60, LOC 현재가 x 1.15, 8주 ----
    def test_first_entry_needs_macd_golden_cross_and_rsi_50_60_a_8_shares_at_115pct(self):
        journal.initialize(self.db)
        ok, _ = self.go(tsc(), self.tio(rsi="52.3", qty=0), at(15, 35))
        a = self.slots(ok)["A"]
        self.assertEqual((a["type"], a["price"], a["qty"]), ("LOC", "115.00", 8))
        self.assertEqual(ok["preflight"]["cycle_day"], 1)
        for r in ("49.99", "60.01", None):                          # RSI 범위 밖/데이터 없음: 주문 없음
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), self.tio(rsi=r, qty=0), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
            self.assertTrue(rep["signals"][0]["signal"].startswith("SPXL_FIRST_ENTRY_"))
        for r in ("50", "55", "60"):                                # 경계값 포함 (55 초과 60 까지 허용)
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), self.tio(rsi=r, qty=0), at(15, 35))
            self.assertIn("A", self.slots(rep))

    def test_first_entry_blocked_when_macd_below_signal_or_missing(self):
        for macd, sig in (("down", "SPXL_FIRST_ENTRY_WAIT_MACD"), (None, "SPXL_FIRST_ENTRY_DATA_UNAVAILABLE")):
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), self.tio(rsi="55", macd=macd, qty=0), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
            self.assertEqual(rep["signals"][0]["signal"], sig)

    def test_first_entry_ignores_uptrend_exception(self):
        """상승추세 예외는 40회 만료 후 새 사이클에만 적용된다. 맨 처음 진입은 상승추세여도 MACD+RSI 가 필요하다."""
        journal.initialize(self.db)
        rep, _ = self.go(tsc(), self.tio(rsi="10", macd="down", uptrend=True, qty=0), at(15, 35))
        self.assertNotIn("A", self.slots(rep))

    # ---- 2회차부터 A(5주 LOC) + B(8주 지정가 평단-1) ----
    def test_day2_plus_a_8_and_b_8_and_day1_a_8_only(self):
        self.seed_sent_buy()
        s = tsc(shares=8, avg="100.00")
        d2, _ = self.go(s, self.tio(qty=8), at(15, 35), n=2)
        slots = self.slots(d2)
        # A 는 ask x 1.15 = 115.00 이지만 같은 실행에 나가는 S(100 x 1.12 = 112.00)보다 높아 키움이 자전거래로 거절하므로 엔진이 S-0.01 = 111.99 로 낮춘다 (2026-12-05)
        self.assertEqual((slots["A"]["type"], slots["A"]["price"], slots["A"]["qty"]), ("LOC", "111.99", 8))
        self.assertEqual((slots["B"]["type"], slots["B"]["price"], slots["B"]["qty"]), ("LIMIT", "99.00", 8))
        self.assertEqual(set(slots) - {"S"}, {"A", "B"})                                 # 하루 최대 매수 2건
        early, _ = self.go(s, self.tio(qty=8), at(9, 40), n=2)
        self.assertNotIn("B", self.slots(early))                                         # B 는 09:45 이후
        d40, _ = self.go(s, self.tio(qty=8), at(15, 36), n=40)                           # 40회차: 평소와 같은 A, B, S
        self.assertEqual(d40["preflight"]["cycle_day"], 40)
        self.assertEqual(set(self.slots(d40)), {"A", "B", "S"})
        self.assertEqual((self.slots(d40)["A"]["qty"], self.slots(d40)["B"]["qty"], self.slots(d40)["S"]["price"]), (8, 8, "112.00"))
        d41, _ = self.go(s, self.tio(qty=8, rsi="10", macd="down", uptrend=True), at(15, 36), n=41)   # 40회 다음날 = 새 1회차(상승추세: 조건 없음)
        self.assertEqual(d41["preflight"]["cycle_day"], 1)
        self.assertEqual({k for k in self.slots(d41) if k != "S"}, {"A"})
        self.assertEqual(self.slots(d41)["A"]["qty"], 8)                                 # 1회차는 8주

    # ---- 40회 만료 후 새 사이클: 상승추세면 조건 없음, 하락추세면 MACD+RSI 50~60 ----
    def rollover(self, io, now=None):
        self.seed_sent_buy()
        return self.go(tsc(shares=8, avg="100.00"), io, now or at(15, 36), n=41)[0]

    def test_rollover_uptrend_starts_without_any_condition(self):
        rep = self.rollover(self.tio(qty=8, rsi="10", macd="down", uptrend=True))
        self.assertIn("A", self.slots(rep))
        self.assertEqual(rep["signals"][0]["signal"], "SPXL_NEW_CYCLE_UPTREND_OK")

    def test_rollover_downtrend_waits_for_macd_and_rsi_but_take_profit_stays(self):
        for kw, sig in ((dict(rsi="55", macd="down"), "SPXL_NEW_CYCLE_WAIT_MACD"),
                        (dict(rsi="45", macd="up"), "SPXL_NEW_CYCLE_WAIT_RSI"),
                        (dict(rsi="61", macd="up"), "SPXL_NEW_CYCLE_WAIT_RSI"),
                        (dict(rsi="55", macd=None), "SPXL_NEW_CYCLE_DATA_UNAVAILABLE")):
            self.db.unlink(missing_ok=True)
            rep = self.rollover(self.tio(qty=8, uptrend=False, **kw))
            self.assertEqual(rep["preflight"]["cycle_day"], 1)
            self.assertNotIn("A", self.slots(rep))                   # 신규 매수 보류
            self.assertNotIn("B", self.slots(rep))
            self.assertIn("S", self.slots(rep))                      # 보유분 익절 주문은 그대로
            self.assertEqual(rep["signals"][0]["signal"], sig)
        self.db.unlink(missing_ok=True)
        rep = self.rollover(self.tio(qty=8, uptrend=False, rsi="60", macd="up"))      # 경계값 60 은 통과
        self.assertEqual(self.slots(rep)["A"]["qty"], 8)
        self.assertEqual(rep["signals"][0]["signal"], "SPXL_NEW_CYCLE_OK")

    def test_rollover_gate_can_be_turned_off(self):
        self.seed_sent_buy()
        s = tsc(shares=8, avg="100.00", params={"rollover_gate": False})
        rep, _ = self.go(s, self.tio(qty=8, rsi="10", macd="down"), at(15, 36), n=41)
        self.assertIn("A", self.slots(rep))                          # 예전처럼 조건 없이 새 사이클

    def test_cycle_start_waits_then_starts_when_first_a_is_sent_after_rollover(self):
        from datetime import datetime
        from qt.core.common import NY
        st = load_strategy("spxl", tsc(shares=8, avg="100.00"))
        rows = [dict(side="BUY", slot="A", state="CANCELLED", trading_day="20260901", filled_qty=0)]
        sess = WeekdaySession()
        ny = datetime(2026, 11, 2, 15, 36, tzinfo=NY)                 # 9/1 기준 월~금 44번째 거래일 -> 40회 만료 후
        self.assertEqual(st.cycle_start("2026-09-01", rows, ny, sess), "2026-11-02")      # 대기: 오늘이 1회차
        self.assertTrue(st._rollover_wait)
        rows.append(dict(side="BUY", slot="A", state="FILLED", trading_day="20261102", filled_qty=8))
        ny2 = datetime(2026, 11, 4, 15, 36, tzinfo=NY)
        self.assertEqual(st.cycle_start("2026-09-01", rows, ny2, sess), "2026-11-02")     # A 가 전송된 날부터 새 사이클
        self.assertFalse(st._rollover_wait)
        ny3 = datetime(2026, 10, 20, 15, 36, tzinfo=NY)               # 아직 40회 이내
        self.assertEqual(st.cycle_start("2026-09-01", rows[:1], ny3, sess), "2026-09-01")
        self.assertFalse(st._rollover_wait)

    def test_cycle_start_after_take_profit_has_no_wait_and_new_cycle_counts_from_next_session(self):
        from datetime import datetime
        from qt.core.common import NY
        st = load_strategy("spxl", tsc(shares=8, avg="100.00"))
        rows = [dict(side="BUY", slot="A", state="CANCELLED", trading_day="20260901", filled_qty=0),
                dict(side="SELL", slot="S", state="FILLED", trading_day="20261030", filled_qty=8)]
        ny = datetime(2026, 11, 2, 15, 36, tzinfo=NY)
        self.assertEqual(st.cycle_start("2026-09-01", rows, ny, WeekdaySession()), "2026-11-02")   # 익절 다음 거래일, 조건 없음
        self.assertFalse(st._rollover_wait)

    # ---- 익절: 매일 장 시작 평단 x 1.12 지정가, 전량 ----
    def test_daily_take_profit_limit_all_shares_at_112pct(self):
        self.seed_sent_buy()
        rep, _ = self.go(tsc(shares=13, avg="100.00"), self.tio(qty=13), at(9, 31), n=5)
        s = self.slots(rep)["S"]
        self.assertEqual((s["type"], s["price"], s["qty"]), ("LIMIT", "112.00", 13))
        none, _ = self.go(tsc(), self.tio(qty=0), at(9, 31), n=5)
        self.assertNotIn("S", self.slots(none))                                          # 보유 0주면 매도 없음
        early, _ = self.go(tsc(shares=13, avg="100.00"), self.tio(qty=13), at(9, 29), n=5)
        self.assertNotIn("S", self.slots(early))

    def _tp_filled(self, day=DAY, qty=13):
        k = journal.reserve(self.db, strategy_id="spxl", symbol="SPXL", trading_day=day,
                            plan=OrderPlan("S", "SELL", qty, "LIMIT", Decimal("112.00"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000777", expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price="112.00")
        journal.set_state(self.db, k, "FILLED", filled_qty=qty)

    def test_tp_fill_stops_buys_that_day_and_next_day_is_cycle_1_without_rsi(self):
        self.seed_sent_buy()
        self._tp_filled()                                           # 11/11 에 전량 익절 체결
        held = tsc(shares=13, avg="100.00")                           # 시드 13주 보유 -> 11/11 전량 익절로 장부 0주
        today, _ = self.go(held, self.tio(qty=0), at(15, 35), n=23)
        self.assertEqual(set(self.slots(today)), set())              # 익절일: 매수 없음
        nxt, sess = self.go(held, self.tio(qty=0, date="20261112", rsi="10"), at(15, 35, 12), n=1)
        self.assertEqual(sess.starts[-1], "2026-11-12")              # 익절 다음 거래일 = 새 1회차
        self.assertEqual(nxt["preflight"]["cycle_day"], 1)
        a = self.slots(nxt)["A"]
        self.assertEqual((a["qty"], a["price"]), (8, "115.00"))      # RSI 10 이어도 진입(RSI 는 맨 처음만)


    def test_sell_fill_larger_than_holdings_blocks_instead_of_crashing(self):
        self.seed_sent_buy()
        self._tp_filled(qty=13)                                      # 장부에는 보유가 없는데 매도 체결 13주가 기록된 비정상 상태
        rep, _ = self.go(tsc(shares=0, avg="0"), self.tio(qty=0), at(15, 35), n=23)
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("LEDGER_SELL_EXCEEDS_HOLDINGS", rep["reason"])
        self.assertEqual(rep["orders"], [])

    # ---- 총 매입금액 1억 원 한도 ----
    def test_total_invested_cap_blocks_buys_but_not_sells_or_valuation(self):
        self.seed_sent_buy()
        s = tsc(shares=8, avg="100.00")
        # 매입금액 9,880만원: B(8x99=$792 -> 1,108,800원)=99,908,800 => 통과, A(8x115=$920 -> 1,288,000원)=100,088,000 > 1억 => 막힘
        rep, _ = self.go(s, self.tio(qty=8, book_krw="98800000"), at(15, 35), n=2)
        st = {o["slot"]: o["status"] for o in rep["orders"]}
        self.assertEqual(st["A"], "SKIPPED_OVER_TOTAL_INVESTED_CAP")
        self.assertEqual(st["B"], "DRY_RUN_NOT_SENT")
        self.assertEqual(st["S"], "DRY_RUN_NOT_SENT")                                    # 매도는 한도와 무관
        full, _ = self.go(s, self.tio(qty=8, book_krw="100000000"), at(15, 36), n=2)
        self.assertEqual(self.slots(full)["A"]["status"], "SKIPPED_OVER_TOTAL_INVESTED_CAP")

    def test_cap_counts_pending_buys_in_same_run(self):
        self.seed_sent_buy()
        s = tsc(shares=8, avg="100.00")
        tr = FakeTransport()
        rep, _ = self.go(s, self.tio(qty=8, book_krw="98000000", cash="100000"), at(15, 35), n=2, live=True, tr=tr)
        st = {o["slot"]: o["status"] for o in rep["orders"]}
        self.assertEqual(st["B"], "ACKED")                                                # 98M + 1,108,800 = 99.11M
        self.assertEqual(st["A"], "SKIPPED_OVER_TOTAL_INVESTED_CAP")                      # A 단독이면 99.29M 로 통과지만 B 접수분이 더해져 100.40M > 1억
        skip = journal.recent_skips(self.db, "spxl", "20260101")
        self.assertEqual([k["reason"] for k in skip], ["SKIPPED_OVER_TOTAL_INVESTED_CAP"])
        self.assertIn('"cap_krw": "100000000"', skip[0]["detail"])

    def test_cap_unknown_book_amount_is_skipped_and_flat_uses_fx_fallback(self):
        self.seed_sent_buy()
        rep, _ = self.go(tsc(shares=8, avg="100.00"), self.tio(qty=8), at(15, 35), n=2)  # 보유 중인데 매입금액 조회값 없음
        self.assertEqual(self.slots(rep)["A"]["status"], "SKIPPED_TOTAL_INVESTED_UNKNOWN")
        flat, _ = self.go(tsc(shares=0, avg="0"), self.tio(qty=0), at(15, 35), n=2)      # 0주: 환율 설정값으로 계산 가능
        self.assertEqual(self.slots(flat)["A"]["status"], "DRY_RUN_NOT_SENT")

    def test_order_notional_cap_applies_per_order(self):
        self.seed_sent_buy()
        rep, _ = self.go(tsc(shares=8, avg="100.00", max_order_notional_usd="850"),
                         self.tio(qty=8, book_krw="1000000"), at(15, 35), n=2)
        st = {o["slot"]: o["status"] for o in rep["orders"]}
        self.assertEqual(st["B"], "DRY_RUN_NOT_SENT")                                    # 792 <= 850
        self.assertEqual(st["A"], "SKIPPED_OVER_NOTIONAL_CAP")                           # 920 > 850

    # ---- 설정 검증 / 실주문 게이트 ----
    def test_bad_qty_settings_blocked(self):
        self.seed_sent_buy()
        for bad in (0, -1, 1001, "abc", 8.5, True):
            st = load_strategy("spxl", tsc(shares=8, avg="100.00", params={"b_qty": bad}))
            with self.assertRaises(Blocked):
                from qt.core.types import Ctx
                n = at(15, 35)
                st.plan_orders(Ctx(now_ny=n, session_open=n, session_close=n, cycle_no=1, cycle_day=2, shares=8,
                                   avg_cost=Decimal("100"), ask=Decimal("100"), bid=Decimal("100"), last_price=Decimal("100"),
                                   ever_bought=True))

    def test_disabled_spxl_cannot_go_live_and_default_config_is_off(self):
        self.assertFalse(CFG["enabled"])
        self.assertFalse(CFG["sell_enabled"])
        off = {**tsc(), "enabled": False}
        tr = FakeTransport()
        with self.assertRaises(Blocked):
            self.go(off, self.tio(rsi="52", qty=0), at(15, 35), live=True, tr=tr)
        self.assertEqual(tr.calls, [])

    def test_live_sell_is_signal_only_until_enabled(self):
        self.seed_sent_buy()
        rep, _ = self.go(tsc(shares=8, avg="100.00"), self.tio(qty=8, book_krw="1000000"), at(9, 31), n=3, live=True)
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")


class SpxlTemplateTests(unittest.TestCase):
    def test_template_is_2_shares_and_tqqq_rules(self):
        self.assertEqual((CFG["symbol"], CFG["cycle_len"], CFG["enabled"], CFG["sell_enabled"]), ("SPXL", 40, False, False))
        self.assertEqual((CFG["params"]["first_qty"], CFG["params"]["a_qty"], CFG["params"]["b_qty"]), (2, 2, 2))
        self.assertEqual((CFG["params"]["rsi_min"], CFG["params"]["rsi_max"], CFG["params"]["a_ref_multiplier"], CFG["params"]["tp_multiplier"]),
                         ("50", "60", "1.15", "1.12"))
        self.assertEqual(CFG["max_total_invested_krw"], "100000000")

    def test_default_qty_is_2_when_params_omitted(self):
        from qt.core.types import Ctx
        n = at(15, 35)
        sc = {**CFG, "params": {k: v for k, v in CFG["params"].items() if k not in ("first_qty", "a_qty", "b_qty")}}
        st = load_strategy("spxl", sc)
        ctx = Ctx(now_ny=n, session_open=n, session_close=n, cycle_no=1, cycle_day=2, shares=2, avg_cost=Decimal("100"),
                  ask=Decimal("100"), bid=Decimal("100"), last_price=Decimal("100"), ever_bought=True)
        plans = {p.slot: p for p in st.plan_orders(ctx)}
        self.assertEqual((plans["A"].qty, plans["B"].qty), (2, 2))


if __name__ == "__main__":
    unittest.main()
