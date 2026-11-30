"""tqqq_pro / sqqq_pro (TQQQ EMA5/10 신호로 TQQQ<->SQQQ 전환) 테스트."""
import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from qt.core import journal
from qt.core.engine import run_strategy
from qt.core.indicators import compute_ema_signal
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeSession, FakeTransport, at

TPL = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]


def cfg(sid, shares=0, avg="0", **params):
    c = TPL[sid]
    return {**c, "enabled": True, "sell_enabled": True, "initial_position": {"shares": shares, "avg_cost": avg},
            "params": {**c["params"], "a_budget_krw": None, "a_qty": 2, **params}}


class PIO(FakeIO):
    def __init__(self, bull=True, **kw):
        kw.setdefault("ask", "50.00"); kw.setdefault("last", "50.00"); kw.setdefault("cash", "5000")
        super().__init__(**kw)
        self.bull, self.trend_calls = bull, 0

    def trend(self, strategy):
        self.trend_calls += 1
        if self.bull is None:
            return None
        a, b = (Decimal("11"), Decimal("10")) if self.bull else (Decimal("10"), Decimal("10"))
        return {"ema_fast": a, "ema_slow": b, "signal_price": Decimal("60"), "last_date": "2026-11-10", "bars": 40}


class ProTests(Base):
    def go(self, sid, io, now, shares=0, avg="0", live=False, **params):
        s = cfg(sid, shares, avg, **params)
        tr = FakeTransport()
        rep = run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), io, now, live=live,
                           transport=tr, arm_token=ARM if live else None)
        return rep, tr

    def slots(self, rep):
        return {o["slot"]: o for o in rep["orders"]}

    # ---- 신호에 따른 매수 ----
    def test_bull_tqqq_buys_loc_2(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=True, qty=0), at(15, 35))
        a = self.slots(rep)["A"]
        self.assertEqual((a["type"], a["qty"], a["price"]), ("LOC", 2, "55.00"))
        self.assertNotIn("X", self.slots(rep))

    def test_bear_tqqq_does_not_buy(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=False, qty=0), at(15, 35))
        self.assertEqual(rep["orders"], [])

    def test_equal_ema_is_bear_sqqq_buys(self):
        rep, _ = self.go("sqqq_pro", PIO(bull=False, qty=0), at(15, 35))
        self.assertEqual(self.slots(rep)["A"]["qty"], 2)
        rep, _ = self.go("sqqq_pro", PIO(bull=True, qty=0), at(15, 35))
        self.assertEqual(rep["orders"], [])

    # ---- 전환 매도 ----
    def test_tqqq_held_on_bear_sells_all_marketable(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=False, qty=5, avg="50"), at(15, 35), shares=5, avg="50")
        x = self.slots(rep)["X"]
        self.assertEqual((x["qty"], x["type"], x["price"]), (5, "LIMIT", "48.48"))   # bid 49.98 x 0.97
        self.assertNotIn("A", self.slots(rep))

    def test_sqqq_held_on_bull_sells_all(self):
        rep, _ = self.go("sqqq_pro", PIO(bull=True, qty=3, avg="50"), at(15, 35), shares=3, avg="50")
        self.assertEqual(self.slots(rep)["X"]["qty"], 3)

    def test_held_and_same_direction_adds_2(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=True, qty=4, avg="50"), at(15, 35), shares=4, avg="50")
        self.assertEqual(set(self.slots(rep)), {"A"})

    # ---- 시간대 / 신호 없음 ----
    def test_outside_window_no_signal_orders_and_no_trend_fetch(self):
        io = PIO(bull=True, qty=0)
        rep, _ = self.go("tqqq_pro", io, at(14, 0))
        self.assertEqual((rep["orders"], io.trend_calls), ([], 0))
        io = PIO(bull=True, qty=0)
        rep, _ = self.go("tqqq_pro", io, at(15, 52))
        self.assertEqual(rep["orders"], [])

    def test_no_signal_data_no_orders(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=None, qty=2, avg="50"), at(15, 35), shares=2, avg="50")
        self.assertEqual(rep["orders"], [])
        self.assertTrue(any("DATA_UNAVAILABLE" in s["signal"] for s in rep["signals"]))

    # ---- 익절 ----
    def test_take_profit_when_bid_reaches_112(self):
        io = PIO(bull=True, qty=3, avg="50", ask="56.02")             # bid 56.00 = 50 x 1.12
        rep, _ = self.go("tqqq_pro", io, at(11, 0), shares=3, avg="50")
        s = self.slots(rep)["S"]
        self.assertEqual((s["qty"], s["price"], s["type"]), (3, "56.00", "LIMIT"))
        self.assertEqual(io.trend_calls, 0)

    def test_no_take_profit_below_target_or_before_open_time(self):
        rep, _ = self.go("tqqq_pro", PIO(bull=True, qty=3, avg="50", ask="55.00"), at(11, 0), shares=3, avg="50")
        self.assertEqual(rep["orders"], [])
        rep, _ = self.go("tqqq_pro", PIO(bull=True, qty=3, avg="50", ask="57.00"), at(9, 31), shares=3, avg="50",
                         s_start_ny="09:45")
        self.assertEqual(rep["orders"], [])

    def test_sqqq_take_profit_too(self):
        rep, _ = self.go("sqqq_pro", PIO(bull=True, qty=2, avg="10", ask="11.25"), at(10, 0), shares=2, avg="10")
        self.assertEqual(self.slots(rep)["S"]["price"], "11.20")

    def test_live_sell_needs_sell_enabled(self):
        s = {**cfg("tqqq_pro", 3, "50"), "sell_enabled": False}
        io = PIO(bull=True, qty=3, avg="50", ask="57.00")
        tr = FakeTransport()
        rep = run_strategy(load_strategy("tqqq_pro", s), s, G, self.db, FakeSession(2), io, at(11, 0), live=True,
                           transport=tr, arm_token=ARM)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")

    # ---- 실주문 흐름 ----
    def test_live_flip_then_no_duplicate(self):
        io = PIO(bull=False, qty=5, avg="50")
        rep, tr = self.go("tqqq_pro", io, at(15, 35), shares=5, avg="50", live=True)
        self.assertEqual([c["slot"] for c in tr.calls], ["X"])
        self.assertEqual(self.slots(rep)["X"]["status"], "ACKED")
        io2 = PIO(bull=False, qty=5, avg="50", open_orders=1, sellable=0)
        s = cfg("tqqq_pro", 5, "50")
        tr2 = FakeTransport()
        rep2 = run_strategy(load_strategy("tqqq_pro", s), s, G, self.db, FakeSession(2), io2, at(15, 40), live=True,
                            transport=tr2, arm_token=ARM)
        self.assertEqual(tr2.calls, [])

    def test_take_profit_filled_today_blocks_buy_and_flip(self):
        journal.initialize(self.db)
        from qt.core.types import OrderPlan
        k = journal.reserve(self.db, strategy_id="tqqq_pro", symbol="TQQQ", trading_day="20261111",
                            plan=OrderPlan("S", "SELL", 2, "LIMIT", Decimal("56"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "FILLED", broker_order_no="000000001", filled_qty=2, expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price="56.00")
        s = cfg("tqqq_pro", 2, "50")
        rep = run_strategy(load_strategy("tqqq_pro", s), s, G, self.db, FakeSession(2), PIO(bull=True, qty=0), at(15, 35),
                           live=False, transport=FakeTransport())
        self.assertEqual(rep["orders"], [])

    # ---- 설정 검증 / 템플릿 ----
    def test_bad_params_blocked(self):
        for bad in ({"a_qty": 0}, {"a_qty": 2.5}, {"ema_fast": 20, "ema_slow": 10}, {"ema_fast": True}):
            with self.assertRaises(Exception):
                s = cfg("tqqq_pro", **bad)
                st = load_strategy("tqqq_pro", s)
                st.plan_orders  # noqa
                self.go("tqqq_pro", PIO(bull=True, qty=0), at(15, 35), **bad)
                raise AssertionError("not blocked")

    def test_templates_disabled_and_signal_symbol(self):
        for sid, sym in (("tqqq_pro", "TQQQ"), ("sqqq_pro", "SQQQ")):
            t = TPL[sid]
            self.assertEqual((t["enabled"], t["sell_enabled"], t["symbol"]), (False, False, sym))
            st = load_strategy(sid, t)
            self.assertEqual((st.signal_symbol, st.ema_fast, st.ema_slow), ("TQQQ", 10, 20))


class EmaSignalTests(unittest.TestCase):
    def rows(self, closes, start=date(2026, 7, 1)):
        from datetime import timedelta
        out, d = [], start
        for c in closes:
            out.append({"dt": d.strftime("%Y%m%d"), "cur_prc": str(c)}); d += timedelta(days=1)
        return out

    def test_includes_current_price_and_drops_today_bar(self):
        base = [100] * 100
        r = self.rows(base)
        today = date(2026, 10, 11)
        r.append({"dt": "20261011", "cur_prc": "1"})                  # 오늘 진행 중 봉은 버린다
        up = compute_ema_signal(r, today, Decimal("120"))
        dn = compute_ema_signal(r, today, Decimal("80"))
        self.assertGreater(up["ema_fast"], up["ema_slow"])
        self.assertLess(dn["ema_fast"], dn["ema_slow"])
        self.assertEqual(up["bars"], 101)

    def test_split_in_history_does_not_flip_signal(self):
        """2:1 분할(가격 반토막)이 있어도 보정되어, 꾸준히 오르는 시계열은 상승 신호를 유지한다."""
        rows = self.rows([200 + i for i in range(60)] + [(260 + i) / 2 for i in range(60)], start=date(2026, 6, 10))
        up = compute_ema_signal(rows, date(2026, 10, 10), Decimal("190"))     # 분할 후 190 = 보정 380 (계속 상승)
        self.assertGreater(up["ema_fast"], up["ema_slow"])
        merged = self.rows([10 - i * 0.01 for i in range(60)] + [(9.4 - i * 0.01) * 4 for i in range(60)], start=date(2026, 6, 10))
        dn = compute_ema_signal(merged, date(2026, 10, 10), Decimal("36"))    # 1:4 병합 후 하락 지속
        self.assertLess(dn["ema_fast"], dn["ema_slow"])

    def test_none_cases(self):
        today = date(2026, 10, 11)
        self.assertIsNone(compute_ema_signal(self.rows([100] * 10), today, Decimal("100")))       # 봉 부족
        self.assertIsNone(compute_ema_signal(self.rows([100] * 80), date(2026, 12, 1), Decimal("100")))  # 오래됨
        self.assertIsNone(compute_ema_signal(self.rows([100] * 80), today, None))
        self.assertIsNone(compute_ema_signal([{"dt": "bad", "cur_prc": "1"}], today, Decimal("1")))


if __name__ == "__main__":
    unittest.main()
