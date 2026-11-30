"""METU 전략 테스트 (qt/strategies/metu.py — QLD 와 독립된 파일). 공통 엔진/안전검사는 test_core 에서 검증한다."""
import json
import unittest
from types import SimpleNamespace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from qt.core import journal
from qt.core.common import NY, Blocked
from qt.core.engine import run_strategy
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, DAY, G, Base, CalSession, FakeTransport, at
from qt.tests.test_qld import QIO, QSession
from qt.tests.test_tqqq import TIO

CFG = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]["metu"]


def tsc(shares=0, avg="0", **params):
    # 규칙 테스트는 주문 수량을 5주로 고정해 템플릿의 실제 수량(30주) 변경에 영향받지 않게 한다
    return {**CFG, "enabled": True, "initial_position": {"shares": shares, "avg_cost": avg},
            "params": {**CFG["params"], "a_qty": 5, "b_qty": 5, "stop_loss_enabled": True, "b_ma_filter": False, **params}}


class MetuTests(Base):
    def go(self, s, io, now, n=1, live=False, tr=None, sess=None):
        sess = sess or QSession(n)
        rep = run_strategy(load_strategy("metu", s), s, G, self.db, sess, io, now, live=live,
                           transport=tr or FakeTransport(), arm_token=ARM if live else None)
        return rep, sess

    def slots(self, rep):
        return {o["slot"]: o for o in rep["orders"]}

    def seed(self, day, slot, side, qty, filled=0, px="100"):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="metu", symbol="METU", trading_day=day,
                            plan=OrderPlan(slot, side, qty, "LIMIT", Decimal(px)))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="0000" + day[-4:] + slot, expect=("UNKNOWN",))
        if filled:
            journal.set_meta(self.db, k, fill_price=px)
            journal.set_state(self.db, k, "FILLED", filled_qty=filled)
        else:
            journal.set_state(self.db, k, "CANCELLED")

    # ---- 설정 ----
    def test_config_loads_metu_py_and_is_off_by_default(self):
        st = load_strategy("metu", CFG)
        self.assertEqual((type(st).__module__, st.symbol, st.exchange, st.cycle_len), ("qt.strategies.metu", "METU", "NASDAQ", 20))
        self.assertNotIn("module", CFG)                                                  # 이제 QLD 코드를 빌려 쓰지 않음
        self.assertFalse(CFG["enabled"])
        self.assertFalse(CFG["sell_enabled"])
        self.assertEqual((CFG["params"]["a_qty"], CFG["params"]["b_qty"], CFG["params"]["tp_multiplier"]), (5, 5, "1.30"))   # METU 은 A/B 5주
        self.assertEqual(CFG["max_order_notional_usd"], "850")

    def test_disabled_cannot_go_live(self):
        s = {**tsc(), "enabled": False}
        tr = FakeTransport()
        with self.assertRaises(Blocked):
            self.go(s, QIO(rsi="52", qty=0), at(15, 35), live=True, tr=tr)
        self.assertEqual(tr.calls, [])

    # ---- 맨 처음 진입: RSI 50~55, A 5주 LOC 현재가 x 1.10 ----
    def test_first_entry_rsi_window_and_a_5_shares(self):
        journal.initialize(self.db)
        ok, _ = self.go(tsc(), QIO(rsi="52.3", qty=0), at(15, 35))
        a = self.slots(ok)["A"]
        self.assertEqual((a["type"], a["price"], a["qty"]), ("LOC", "110.00", 5))
        self.assertEqual(ok["preflight"]["cycle_day"], 1)
        for r in ("49.99", "55.01", None):                                              # 범위 밖/데이터 없음: 주문 없음
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), QIO(rsi=r, qty=0), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
            self.assertTrue(rep["signals"][0]["signal"].startswith("METU_FIRST_ENTRY_"))
        for r in ("50", "55"):                                                          # 경계값 포함
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), QIO(rsi=r, qty=0), at(15, 35))
            self.assertIn("A", self.slots(rep))

    # ---- 사이클 20회, 1회차 A 만, 2회차부터 A+B ----
    def test_template_five_share_orders_and_price_scaling(self):
        s = {**CFG, "enabled": True, "initial_position": {"shares": 5, "avg_cost": "10.00"},     # 템플릿 그대로(5주) + 체결된 1회차 5주
             "params": {**CFG["params"], "b_ma_filter": False}}                                   # (200일선 필터는 아래 별도 테스트)
        self.seed("20261105", "A", "BUY", 5, filled=5, px="10.00")                              # 완료된 1회차 -> 오늘 2회차
        rep, _ = self.go(s, TIO(rsi="52", qty=10, book_krw="10000000", ask="10.33", last="10.33", cash="5000"), at(15, 35), n=2)
        slots = self.slots(rep)
        self.assertEqual((slots["A"]["qty"], slots["A"]["price"], slots["A"]["status"]), (5, "11.36", "DRY_RUN_NOT_SENT"))   # 10.33 x 1.10
        self.assertEqual((slots["B"]["qty"], slots["B"]["price"], slots["B"]["status"]), (5, "9.00", "DRY_RUN_NOT_SENT"))    # 평균단가 10.00 - 1.00
        self.assertEqual(slots["S"]["qty"], 2)                                                    # 보유 10주의 20%

    def test_per_order_cap_covers_historical_high_price_at_15_shares(self):
        # 과거 최고 종가 $40.09 에서 A 15주 한 건 = 15 x 40.09 x 1.10 = $661 <= 주문당 한도 $850
        self.assertLessEqual(15 * Decimal("40.09") * Decimal("1.10"), Decimal(CFG["max_order_notional_usd"]))

    def fill_days(self, n, start=date(2026, 10, 1), qty=1, px="10.00"):
        """A 매수가 체결된 거래일 n개(평일)를 저널에 만든다. 반환: 날짜 문자열 목록."""
        out, d = [], start
        while len(out) < n:
            if d.weekday() < 5:
                out.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
        for day in out:
            self.seed(day, "A", "BUY", qty, filled=qty, px=px)
        return out

    def test_day1_a_only_day2_plus_a_and_b_and_cycle_counts_only_filled_days(self):
        s = {**tsc(shares=0), "history_start": "20261001"}
        self.seed("20261105", "A", "BUY", 5, filled=5, px="10.00")                       # 체결된 1회차
        d2, _ = self.go(s, QIO(rsi="52", qty=5, ask="10.00", last="10.00"), at(15, 35))
        slots = self.slots(d2)
        self.assertEqual((slots["A"]["type"], slots["A"]["price"], slots["A"]["qty"]), ("LOC", "11.00", 5))
        self.assertEqual((slots["B"]["type"], slots["B"]["price"], slots["B"]["qty"]), ("LIMIT", "9.00", 5))   # 평균단가 - $1
        early, _ = self.go(s, QIO(rsi="52", qty=5, ask="10.00", last="10.00"), at(9, 40))
        self.assertNotIn("B", self.slots(early))                                         # B 는 09:45 이후

    def test_cycle_day_counts_only_days_with_a_or_b_fill(self):
        s = {**tsc(shares=0), "history_start": "20261001"}
        st = load_strategy("metu", s)
        self.seed("20261102", "A", "BUY", 5, filled=0)                                   # 접수만 되고 체결 안 됨(취소)
        self.seed("20261103", "B", "BUY", 5, filled=0)
        self.seed("20261104", "A", "BUY", 5, filled=5, px="10.00")                       # 체결된 날
        self.seed("20261105", "B", "BUY", 5, filled=5, px="10.00")                       # B 만 체결돼도 회차 인정
        rows = [dict(r) for r in journal.intents(self.db, "metu")]
        ctx = SimpleNamespace(now_ny=at(15, 35), history_rows=rows, shares=10)
        self.assertEqual(st.cycle_state(ctx)[0], 3)                                     # 체결일 2일 완료 -> 오늘은 3회차
        self.assertEqual(st.cycle_state(ctx)[3], 2)

    def test_20_filled_days_complete_cycle_and_21st_day_is_new_cycle_day_1(self):
        s = {**tsc(shares=0), "history_start": "20261001"}
        self.fill_days(19)
        d20, _ = self.go(s, QIO(rsi="52", qty=19, ask="10.00", last="10.00"), at(15, 36))
        self.assertTrue({"A", "B"} <= set(self.slots(d20)))                              # 19일 체결 완료 -> 오늘 20회차: B 가능
        self.seed("20261029", "A", "BUY", 1, filled=1, px="10.00")                       # 20번째 체결일
        d21, _ = self.go(s, QIO(rsi="52", qty=20, ask="10.00", last="10.00"), at(15, 37))
        self.assertNotIn("B", self.slots(d21))                                           # 새 사이클 1회차: A 만 (+익절 기회)
        self.assertEqual(set(self.slots(d21)), {"A", "S"})

    def test_rollover_day1_ignores_macd_but_day2_needs_it(self):
        s = {**tsc(shares=0), "history_start": "20261001"}
        self.fill_days(20)
        down1, _ = self.go(s, TIO(rsi="30", macd="down", qty=20, ask="10.00", last="10.00"), at(15, 35))
        self.assertIn("A", self.slots(down1))                                            # 20회 만료 후 새 1회차: MACD 안 봄
        self.assertNotIn("METU_BUY_WAIT_MACD", [x["signal"] for x in down1["signals"]])
        self.seed("20261030", "A", "BUY", 5, filled=5, px="10.00")                       # 새 사이클 1회차 체결
        down2, _ = self.go(s, TIO(rsi="30", macd="down", qty=25, ask="10.00", last="10.00"), at(15, 36))
        self.assertNotIn("A", self.slots(down2))                                         # 2회차부터는 MACD 필요

    # ---- 익절: 평균단가 x 1.30, 보유의 20%(내림), 5주 미만이면 없음, 사이클당 1회 ----
    def test_take_profit_20pct_at_130_and_none_below_5_shares(self):
        self.seed("20261105", "A", "BUY", 5)
        rep, _ = self.go(tsc(shares=11, avg="10.00"), QIO(rsi="52", qty=11, ask="10.00", last="10.00"), at(9, 31), n=5)
        s = self.slots(rep)["S"]
        self.assertEqual((s["type"], s["price"], s["qty"]), ("LIMIT", "13.00", 2))       # 11주의 20% = 2.2 -> 2주
        four, _ = self.go(tsc(shares=4, avg="10.00"), QIO(rsi="52", qty=4, ask="10.00", last="10.00"), at(9, 32), n=5)
        self.assertNotIn("S", self.slots(four))
        five, _ = self.go(tsc(shares=5, avg="10.00"), QIO(rsi="52", qty=5, ask="10.00", last="10.00"), at(9, 33), n=5)
        self.assertEqual(self.slots(five)["S"]["qty"], 1)
        with self.assertRaises(Blocked):
            self.go(tsc(shares=11, avg="10.00", tp_sell_fraction="20"), QIO(rsi="52", qty=11), at(9, 34), n=5)

    def test_tp_fill_today_stops_buys(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        self.seed(DAY, "S", "SELL", 2, filled=2, px="13.00")
        today, _ = self.go(tsc(shares=0), QIO(rsi="52", qty=8, ask="10.00", last="10.00"), at(15, 35))
        self.assertEqual(set(self.slots(today)), set())                                  # 익절 당일: 매수 없음
        self.assertEqual(today["signals"][0]["signal"], "METU_TAKE_PROFIT_FILLED_TODAY")

    def test_tp_once_per_cycle_and_new_cycle_restores_chance(self):
        s = {**tsc(shares=0), "history_start": "20261001"}
        days = self.fill_days(10)
        self.seed("20261015", "S", "SELL", 2, filled=2, px="13.00")                      # 이번 사이클에서 이미 익절
        nxt, _ = self.go(s, QIO(rsi="52", qty=8, ask="10.00", last="10.00"), at(15, 35))
        self.assertEqual(set(self.slots(nxt)), {"A", "B"})                               # 같은 사이클: 매수 재개, 두 번째 익절 없음
        self.db.unlink(missing_ok=True)
        self.fill_days(20)
        self.seed("20261015", "S", "SELL", 2, filled=2, px="13.00")                      # 첫 사이클(20회) 안에서 한 익절
        new, _ = self.go(s, QIO(rsi="52", qty=18, ask="10.00", last="10.00"), at(15, 36))
        self.assertEqual(set(self.slots(new)), {"A", "S"})                               # 새 사이클: 익절 기회 복원

    # ---- 첫 진입: MACD > 시그널 + RSI 50~55 ----
    def test_first_entry_needs_macd_above_signal(self):
        for m in ("down", None):
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(tsc(), TIO(rsi="52", macd=m, qty=0, ask="10.00", last="10.00"), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
        self.db.unlink(missing_ok=True)
        rep, _ = self.go(tsc(), TIO(rsi="52", macd="down", qty=0, ask="10.00", last="10.00"), at(15, 35))
        self.assertEqual(rep["signals"][0]["signal"], "METU_FIRST_ENTRY_WAIT_MACD")

    def test_unfilled_buy_does_not_end_first_entry_condition(self):
        self.seed("20261105", "A", "BUY", 5, filled=0)                                    # A 가 나갔지만 체결 안 됨 -> 아직 첫 진입 전
        rep, _ = self.go(tsc(), TIO(rsi="52", macd="down", qty=0, ask="10.00", last="10.00"), at(15, 35))
        self.assertNotIn("A", self.slots(rep))
        ok, _ = self.go(tsc(), TIO(rsi="52", macd="up", qty=0, ask="10.00", last="10.00"), at(15, 36))
        self.assertIn("A", self.slots(ok))

    # ---- 손절: 평균단가 x 0.75 이하 전량, 손절일 매수 없음 ----
    def test_stop_loss_sells_all_when_price_at_or_below_75pct_of_avg(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        s = tsc(shares=0)
        rep, _ = self.go(s, QIO(rsi="52", qty=10, ask="7.50", last="7.50"), at(15, 35))
        self.assertEqual(set(self.slots(rep)), {"L"})                                    # A/B/S 없음
        l = self.slots(rep)["L"]
        self.assertEqual((l["type"], l["qty"], l["price"]), ("LIMIT", 10, "7.26"))      # 매수호가 7.48 x 0.97
        for last in ("7.51", "9.00"):
            above, _ = self.go(s, QIO(rsi="52", qty=10, ask="7.51", last=last), at(15, 35))
            self.assertNotIn("L", self.slots(above))

    def test_template_default_has_no_stop_loss(self):
        self.assertIs(CFG["params"]["stop_loss_enabled"], False)
        s = {**CFG, "enabled": True, "initial_position": {"shares": 10, "avg_cost": "10"}}
        rep, _ = self.go(s, QIO(rsi="52", qty=10, ask="7.00", last="7.00"), at(15, 35))
        self.assertNotIn("L", self.slots(rep))                                           # 평단 -30% 여도 손절 없음

    # ---- B 는 전일 종가가 200일선 위일 때만 ----
    def test_b_needs_previous_close_above_200d_ma(self):
        class MIO(TIO):
            def __init__(self, ma, pc="12", **kw):
                super().__init__(**kw)
                self.ma, self.pc = ma, pc

            def trend(self, strategy):
                t = super().trend(strategy)
                return None if t is None else {**t, "previous_close": Decimal(self.pc),
                                               "sma200": None if self.ma is None else Decimal(self.ma)}
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        s = tsc(shares=0, b_ma_filter=True)
        up, _ = self.go(s, MIO("10", rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 35))
        self.assertIn("B", self.slots(up))                                               # 전일 종가 12 > 200일선 10
        td = [x for x in up["signals"] if x["signal"] == "METU_TREND_DATA"][0]
        self.assertEqual((td["sma200"], td["above_ma200"]), ("10.00", True))
        for ma in ("12", "13"):
            rep, _ = self.go(s, MIO(ma, rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 36))
            self.assertNotIn("B", self.slots(rep))                                       # 같거나 아래: B 없음
            self.assertIn("A", self.slots(rep))                                          # A 는 그대로
        none, _ = self.go(s, MIO(None, rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 37))
        self.assertNotIn("B", self.slots(none))                                          # 200일 데이터 없음: B 없음
        self.assertIn("METU_B_MA200_DATA_UNAVAILABLE", [x["signal"] for x in none["signals"]])
        below, _ = self.go(s, MIO("13", rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 38))
        self.assertIn("METU_B_BELOW_MA200", [x["signal"] for x in below["signals"]])
        off, _ = self.go(tsc(shares=0, b_ma_filter=False), MIO("13", rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 39))
        self.assertIn("B", self.slots(off))                                              # 필터를 끄면 예전처럼

    def test_template_default_has_ma_filter_on(self):
        self.assertIs(CFG["params"]["b_ma_filter"], True)

    def test_stop_loss_only_in_a_window_and_can_be_turned_off(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        morning, _ = self.go(tsc(shares=0), QIO(rsi="52", qty=10, ask="7.00", last="7.00"), at(12, 0))
        self.assertNotIn("L", self.slots(morning))
        off, _ = self.go(tsc(shares=0, stop_loss_enabled=False), QIO(rsi="52", qty=10, ask="7.00", last="7.00"), at(15, 35))
        self.assertNotIn("L", self.slots(off))
        for bad in ("75", "0", "1.2"):
            with self.assertRaises(Blocked):
                self.go(tsc(shares=0, stop_loss_multiplier=bad), QIO(rsi="52", qty=10, ask="7.00", last="7.00"), at(15, 35))

    def test_stop_loss_day_has_no_other_orders(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        self.seed(DAY, "L", "SELL", 10, filled=10, px="7.30")                             # 오늘 손절 체결
        rep, _ = self.go(tsc(shares=0), TIO(rsi="52", macd="up", qty=0, ask="7.50", last="7.50"), at(15, 40))
        self.assertEqual(set(self.slots(rep)), set())                                    # 첫 진입 조건이 맞아도 손절일에는 매수 없음
        self.assertEqual(rep["signals"][0]["signal"], "METU_STOP_LOSS_TODAY")

    def test_after_stop_loss_cycle_resets_and_first_entry_condition_applies_again(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        self.seed("20261109", "L", "SELL", 10, filled=10, px="7.30")                      # 손절 체결 -> 회차 0
        s = tsc(shares=0)
        blocked, _ = self.go(s, TIO(rsi="52", macd="down", qty=0, ask="7.50", last="7.50"), at(15, 35))
        self.assertNotIn("A", self.slots(blocked))                                       # MACD 가 시그널 아래: 첫 진입 대기
        self.assertEqual(blocked["signals"][0]["signal"], "METU_FIRST_ENTRY_WAIT_MACD")
        rsi_out, _ = self.go(s, TIO(rsi="60", macd="up", qty=0, ask="7.50", last="7.50"), at(15, 36))
        self.assertNotIn("A", self.slots(rsi_out))                                       # 손절 후 재시작도 RSI 50~55 필요(60 이면 대기)
        self.assertEqual(rsi_out["signals"][0]["signal"], "METU_FIRST_ENTRY_WAIT_RSI")
        ok, _ = self.go(s, TIO(rsi="52", macd="up", qty=0, ask="7.50", last="7.50"), at(15, 37))
        self.assertEqual(set(self.slots(ok)), {"A"})                                     # 조건 충족: 1회차 A 만

    def test_after_restart_first_fill_completes_day1_then_b_is_allowed(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        self.seed("20261109", "L", "SELL", 10, filled=10, px="7.30")
        self.seed("20261110", "A", "BUY", 5, filled=5, px="7.60")                         # 재시작 1회차 체결
        rep, _ = self.go(tsc(shares=0), QIO(rsi="52", qty=5, ask="7.50", last="7.50"), at(15, 35))
        self.assertTrue({"A", "B"} <= set(self.slots(rep)))                              # 오늘 2회차: A + B
        self.assertNotIn("L", self.slots(rep))                                           # 평균 7.60 의 75% = 5.70 보다 높음

    def test_report_cycle_text_counts_filled_days_and_marks_restart(self):
        st = load_strategy("metu", tsc(shares=0))
        self.assertIn("첫 진입 대기", st.report_cycle_text(None, [], at(17, 0)))
        rows = [{"trading_day": "20261105", "slot": "A", "side": "BUY", "filled_qty": 5, "state": "FILLED"},
                {"trading_day": "20261106", "slot": "A", "side": "BUY", "filled_qty": 0, "state": "CANCELLED"},
                {"trading_day": "20261110", "slot": "B", "side": "BUY", "filled_qty": 5, "state": "FILLED"}]
        self.assertIn("2 회차 완료 (2/20", st.report_cycle_text(None, rows, at(17, 0)))
        rows.append({"trading_day": "20261110", "slot": "L", "side": "SELL", "filled_qty": 10, "state": "FILLED"})
        self.assertIn("첫 진입 대기", st.report_cycle_text(None, rows, at(17, 0, 12)))     # 손절 이후 0 에서 다시 시작

    # ---- 첫 진입 이후 모든 매수(A, B)는 MACD > 시그널 일 때만 ----
    def test_all_later_buys_need_macd_above_signal_but_sells_do_not(self):
        self.seed("20261105", "A", "BUY", 10, filled=10, px="10.00")
        s = tsc(shares=0)
        up, _ = self.go(s, TIO(rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(15, 35))
        self.assertEqual(set(self.slots(up)), {"A", "B", "S"})                          # RSI 는 무관(첫 진입이 아님)
        for m in ("down", None):
            rep, _ = self.go(s, TIO(rsi="30", macd=m, qty=10, ask="10.00", last="10.00"), at(15, 36))
            self.assertEqual(set(self.slots(rep)), {"S"})                              # A/B 보류, 익절 주문은 그대로
        down, _ = self.go(s, TIO(rsi="30", macd="down", qty=10, ask="10.00", last="10.00"), at(15, 37))
        self.assertIn("METU_BUY_WAIT_MACD", [x["signal"] for x in down["signals"]])
        early, _ = self.go(s, TIO(rsi="30", macd="down", qty=10, ask="10.00", last="10.00"), at(10, 0))
        self.assertNotIn("B", self.slots(early))                                       # 09:45 B 도 MACD 조건
        early_up, _ = self.go(s, TIO(rsi="30", macd="up", qty=10, ask="10.00", last="10.00"), at(10, 1))
        self.assertIn("B", self.slots(early_up))

    # ---- 총 매입금액 한도 1억 원 (METU 종목의 매입금액 기준, 평가금액 무관) ----
    def test_total_invested_cap_in_template(self):
        self.assertEqual(CFG["max_total_invested_krw"], "100000000")
        self.assertEqual(CFG["params"]["fx_krw_per_usd"], "1400")                        # 보유 0주일 때 한도 계산용 환율 기본값

    def test_flat_account_uses_fx_fallback_and_first_order_passes(self):
        rep, _ = self.go(tsc(), TIO(rsi="52", qty=0, ask="10.00", last="10.00", cash="5000"), at(15, 35))
        self.assertEqual(self.slots(rep)["A"]["status"], "DRY_RUN_NOT_SENT")             # 환율 기본값이 없으면 TOTAL_INVESTED_UNKNOWN 으로 막힘

    def test_buys_blocked_near_cap_but_sells_and_valuation_unaffected(self):
        self.seed("20261105", "A", "BUY", 5, filled=5, px="10.00")
        s = tsc(shares=7, avg="10.00")
        ok, _ = self.go(s, TIO(rsi="52", qty=12, book_krw="10000000", ask="10.00", last="10.00", cash="5000"), at(15, 35), n=5)
        self.assertEqual({k: v["status"] for k, v in self.slots(ok).items()},
                         {"S": "DRY_RUN_NOT_SENT", "B": "DRY_RUN_NOT_SENT", "A": "DRY_RUN_NOT_SENT"})
        # 매입금액 9,995만원: A 5주 x $11 x 1,400 = 77,000원 -> 100,027,000원 > 1억 이라 매수만 막힘 (평가금액이 커도 무관)
        near, _ = self.go(s, TIO(rsi="52", qty=12, book_krw="99950000", ask="10.00", last="10.00", cash="5000"), at(15, 36), n=5)
        st = {k: v["status"] for k, v in self.slots(near).items()}
        self.assertEqual((st["A"], st["B"]), ("SKIPPED_OVER_TOTAL_INVESTED_CAP",) * 2)
        self.assertEqual(st["S"], "DRY_RUN_NOT_SENT")                                    # 매도는 한도와 무관

    def test_unknown_book_amount_with_holdings_is_skipped(self):
        self.seed("20261105", "A", "BUY", 5)
        rep, _ = self.go(tsc(shares=12, avg="10.00"), TIO(rsi="52", qty=12, ask="10.00", last="10.00", cash="5000"), at(15, 35), n=5)
        self.assertEqual(self.slots(rep)["A"]["status"], "SKIPPED_TOTAL_INVESTED_UNKNOWN")

    def test_pending_buys_count_toward_cap_in_live_run(self):
        self.seed("20261105", "A", "BUY", 5, filled=5, px="10.00")
        s = {**tsc(shares=7, avg="10.00"), "enabled": True}
        tr = FakeTransport()
        # 매입금액 9,990만원: B(5주 x $9 x 1,400 = 63,000원)=99,963,000 통과 -> 접수 후 A(77,000원)는 접수분 합산 100,040,000 > 1억
        rep, _ = self.go(s, TIO(rsi="52", qty=12, book_krw="99900000", ask="10.00", last="10.00", cash="5000"), at(15, 35), n=5,
                         live=True, tr=tr)
        st = {k: v["status"] for k, v in self.slots(rep).items()}
        self.assertEqual((st["B"], st["A"]), ("ACKED", "SKIPPED_OVER_TOTAL_INVESTED_CAP"))
        sk = journal.recent_skips(self.db, "metu", "20260101")
        self.assertEqual([k["reason"] for k in sk], ["SKIPPED_OVER_TOTAL_INVESTED_CAP"])

    # ---- 리포트 문구 ----
    def test_sell_status_lines(self):
        st = load_strategy("metu", CFG)
        self.assertTrue(st.sell_status(4, Decimal("10"), 0).startswith("[익절] 보유 4주 - 5주 미만이라 익절 주문 없음"))
        self.assertIn("$13.00 지정가 2주(보유의 20%)", st.sell_status(10, Decimal("10"), 0))
        self.assertNotIn("[손절]", st.sell_status(10, Decimal("10"), 0))                 # 기본값: 손절 없음
        st_on = load_strategy("metu", {**CFG, "params": {**CFG["params"], "stop_loss_enabled": True}})
        self.assertIn("[손절] 장 마감 전 현재가 $7.50 이하이면 전량 매도", st_on.sell_status(10, Decimal("10"), 0))
        self.assertIn("이번 사이클 익절 완료", st.sell_status(10, Decimal("10"), 1))
        self.assertIn("꺼져 있어", st.sell_status(10, Decimal("10"), 0, sell_enabled=False))
        self.assertEqual(st.sell_status(0, Decimal("0"), 0), "[익절] 보유 없음 - 익절 주문 없음")

    # ---- 초기 동일성: metu.py 가 QLD 규칙과 같은 결과를 내는지 (METU 만의 변경을 일부러 넣을 때는 이 테스트를 지우면 됨) ----
    def test_backtest_stop_loss_sells_all_and_resets(self):
        from decimal import Decimal as D
        from qt.backtest import build_strategy, simulate
        out, d = [], date(2026, 1, 5)
        prices = [100 + (1 if i % 2 else 0) for i in range(60)] + [90, 80, 74, 70] + [70 + (1 if i % 2 else 0) for i in range(10)]
        for p in prices:
            while d.weekday() >= 5:
                d += timedelta(days=1)
            out.append({"d": d, "o": D(p), "h": D(p), "l": D(p), "c": D(p)}); d += timedelta(days=1)
        cfgp = str(Path(__file__).resolve().parent / "template_config.json")
        st = build_strategy("metu", cfgp, a_qty=5, b_qty=5)[0]
        st.params["stop_loss_enabled"] = True
        r = simulate(out, st, init_shares=0)
        stops = [t for t in r["trades"] if t["slot"] == "L"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["shares_after"], 0)                                    # 손절은 전량
        self.assertIn(stops[0]["date"], (out[62]["d"], out[63]["d"]))                      # 종가가 평균단가 x 0.75 이하가 되는 날
        self.assertFalse([t for t in r["trades"] if t["side"] == "BUY" and t["date"] == stops[0]["date"] and t["slot"] == "A"])


if __name__ == "__main__":
    unittest.main()
