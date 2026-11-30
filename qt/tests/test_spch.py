"""SPCH 전략 테스트 (공통 엔진/안전검사는 test_core 에서 검증, 여기선 SPCH 규칙만)."""
import json
import unittest
from decimal import Decimal
from pathlib import Path

from qt.core import journal
from qt.core.engine import run_strategy
from qt.core.indicators import compute_trend, rsi_wilder
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, DAY, G, Base, FakeIO, FakeTransport, at

CFG = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]["spch"]


def qsc(shares=0, avg="0", **params):
    return {**CFG, "enabled": True, "initial_position": {"shares": shares, "avg_cost": avg},
            "params": {**CFG["params"], **params}}


class QSession:
    def __init__(self, n=1):
        self.n, self.starts = n, []

    def info(self, ny, first):
        self.starts.append(first)
        return {"is_session": True, "n_sessions": self.n,
                "open": ny.replace(hour=9, minute=30, second=0, microsecond=0),
                "close": ny.replace(hour=16, minute=0, second=0, microsecond=0)}

    def next_session(self, d):
        return {"20261111": "2026-11-12", "20261110": "2026-11-11"}[d]


class QIO(FakeIO):
    def __init__(self, rsi=None, macd="up", **kw):
        kw.setdefault("ask", "100.00"); kw.setdefault("last", "100.00"); kw.setdefault("cash", "5000")
        super().__init__(**kw)
        self.rsi, self.macd, self.trend_calls = rsi, macd, 0

    def trend(self, strategy):
        self.trend_calls += 1
        return None if self.rsi is None else {"previous_close": Decimal("100"), "ema20": Decimal("1"),
                                              "ema60": Decimal("1"), "rsi14": Decimal(self.rsi),
                                              "macd": None if self.macd is None else Decimal("1"),
                                              "macd_signal": None if self.macd is None else
                                              (Decimal("0.5") if self.macd == "up" else Decimal("1.5") if self.macd == "down" else Decimal("1"))}


class SpchTests(Base):
    def go(self, s, io, now, n=1, live=False, tr=None, sess=None):
        sess = sess or QSession(n)
        rep = run_strategy(load_strategy("spch", s), s, G, self.db, sess, io, now, live=live,
                           transport=tr or FakeTransport(), arm_token=ARM if live else None)
        return rep, sess

    def slots(self, rep):
        return {o["slot"]: o for o in rep["orders"]}

    def seed_sent_buy(self, day="20261105"):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="spch", symbol="SPCH", trading_day=day,
                            plan=OrderPlan("A", "BUY", 1, "LOC", Decimal("110"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "CANCELLED", broker_order_no="000000001", expect=("UNKNOWN",))

    # ---- 1회차 진입 (RSI) ----
    def test_first_entry_requires_rsi_50_55(self):
        journal.initialize(self.db)
        ok, _ = self.go(qsc(), QIO(rsi="52.3", qty=0), at(15, 35))
        a = self.slots(ok)["A"]
        self.assertEqual((a["type"], a["price"], a["qty"]), ("LOC", "110.00", 8))   # 고정 8주
        self.assertEqual(ok["preflight"]["cycle_day"], 1)
        for r in ("49.99", "55.01", None):
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(qsc(), QIO(rsi=r, qty=0), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
            self.assertTrue(rep["signals"][0]["signal"].startswith("SPCH_FIRST_ENTRY_"))

    def test_first_entry_requires_macd_above_signal(self):
        for m in ("down", "equal", None):
            self.db.unlink(missing_ok=True)
            rep, _ = self.go(qsc(), QIO(rsi="52", macd=m, qty=0), at(15, 35))
            self.assertNotIn("A", self.slots(rep))
            self.assertTrue(rep["signals"][0]["signal"].startswith("SPCH_FIRST_ENTRY_"))
        self.db.unlink(missing_ok=True)
        rep, _ = self.go(qsc(), QIO(rsi="52", macd="down", qty=0), at(15, 35))
        self.assertEqual(rep["signals"][0]["signal"], "SPCH_FIRST_ENTRY_WAIT_MACD")

    def test_rsi_not_fetched_outside_a_window_or_after_first_buy(self):
        io = QIO(rsi="52", qty=0)
        self.go(qsc(), io, at(10, 0))
        self.assertEqual(io.trend_calls, 0)
        self.seed_sent_buy()
        io2 = QIO(rsi="70", qty=0)                                    # 이미 매수 이력: RSI 무관
        rep, _ = self.go(qsc(), io2, at(15, 35), n=3)
        self.assertEqual(io2.trend_calls, 0)
        self.assertIn("A", self.slots(rep))

    # ---- 1회차 A 만 / 2회차부터 A+B ----
    def test_day1_a_only_then_a_and_b(self):
        self.seed_sent_buy()
        s = qsc(shares=7, avg="100.00")
        d1, _ = self.go(s, QIO(qty=7), at(15, 35), n=21)               # 20회 다음날 = 새 1회차, RSI 없음
        self.assertEqual(d1["preflight"]["cycle_day"], 1)
        self.assertEqual(set(self.slots(d1)), {"A", "S"})
        d2, _ = self.go(s, QIO(qty=7), at(15, 36), n=2)
        b = self.slots(d2)["B"]
        self.assertEqual((b["type"], b["price"], b["qty"]), ("LIMIT", "99.00", 8))   # 고정 8주
        early, _ = self.go(s, QIO(qty=7), at(9, 40), n=2)
        self.assertNotIn("B", self.slots(early))                       # B 는 09:45 이후

    # ---- 익절 ----
    def test_take_profit_20pct_at_avg_x_1_30_and_none_below_5_shares(self):
        self.seed_sent_buy()
        rep, _ = self.go(qsc(shares=11, avg="100.00"), QIO(qty=11), at(9, 31), n=5)
        s = self.slots(rep)["S"]
        self.assertEqual((s["type"], s["price"], s["qty"]), ("LIMIT", "130.00", 2))               # 11주의 20% = 2.2 -> 2주
        four, _ = self.go(qsc(shares=4, avg="100.00"), QIO(qty=4), at(9, 32), n=5)
        self.assertNotIn("S", self.slots(four))                                                    # 4주: 20% 내림 0주 -> 매도 없음
        five, _ = self.go(qsc(shares=5, avg="100.00"), QIO(qty=5), at(9, 32), n=5)
        self.assertEqual(self.slots(five)["S"]["qty"], 1)                                          # 5주부터 1주
        legacy, _ = self.go(qsc(shares=11, avg="100.00", tp_fraction="0.50"), QIO(qty=11), at(9, 33), n=5)
        self.assertEqual(self.slots(legacy)["S"]["qty"], 2)                                        # 예전 tp_fraction(0.50) 설정은 무시
        from qt.core.common import Blocked
        with self.assertRaises(Blocked):
            self.go(qsc(shares=11, avg="100.00", tp_sell_fraction="20"), QIO(qty=11), at(9, 34), n=5)
    def _tp_filled(self, day=DAY, qty=5):
        k = journal.reserve(self.db, strategy_id="spch", symbol="SPCH", trading_day=day,
                            plan=OrderPlan("S", "SELL", qty, "LIMIT", Decimal("130.00"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000777", expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price="130.00")
        journal.set_state(self.db, k, "FILLED", filled_qty=qty)

    def test_tp_fill_day_stops_buys_cycle_continues_and_one_take_profit_per_cycle(self):
        self.seed_sent_buy()
        self._tp_filled()
        s = qsc(shares=10, avg="100.00")
        today, sess = self.go(s, QIO(qty=5), at(15, 35), n=13)        # 익절 당일: 매수 없음
        self.assertEqual(set(self.slots(today)), set())                # S 는 이미 냄, A/B 없음
        self.assertEqual(today["signals"][0]["signal"], "SPCH_TAKE_PROFIT_FILLED_TODAY")
        self.assertEqual(sess.starts[-1], "2026-11-05")
        nxt, sess2 = self.go(s, QIO(qty=5, date="20261112"), at(15, 35, 12), n=14)
        self.assertEqual(sess2.starts[-1], "2026-11-05")               # 회차 초기화 없음: 사이클 시작일 그대로
        self.assertEqual(nxt["preflight"]["cycle_day"], 14)
        self.assertEqual(nxt["preflight"]["shares"], 5)                # 남은 50% 유지, 평단 유지
        self.assertEqual(nxt["preflight"]["avg_cost"], "100.00")
        self.assertEqual(set(self.slots(nxt)), {"A", "B"})            # 같은 사이클 계속: A+B 만, 두 번째 익절(S) 없음
        # 날짜를 구분하는 달력으로: 21번째 거래일 = 새 사이클 1회차(SPCH 사이클은 20회). 이전 사이클(11/11)의 익절은 새 사이클을 막지 않음
        from datetime import date, datetime, timedelta
        from qt.core.common import NY
        from qt.tests.test_core import CalSession
        d41, k = date(2026, 11, 5), 1
        while k < 21:
            d41 += timedelta(days=1)
            k += 1 if d41.weekday() < 5 else 0
        new_cycle, _ = self.go(s, QIO(qty=5, date=d41.strftime("%Y%m%d")),
                               datetime(d41.year, d41.month, d41.day, 15, 36, tzinfo=NY), sess=CalSession())
        self.assertEqual((new_cycle["preflight"]["cycle_day"], new_cycle["preflight"]["cycle_no"]), (1, 2))
        self.assertEqual(set(self.slots(new_cycle)), {"A", "S"})      # 40회 다음 날 = 새 1회차, 익절 기회 복원 (RSI 조건 없음)

    def test_live_sell_is_signal_only_until_enabled(self):
        self.seed_sent_buy()
        rep, _ = self.go(qsc(shares=5, avg="100.00"), QIO(qty=5), at(9, 31), n=3, live=True)
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")


    # ---- 사이클 20회 ----
    def test_cycle_is_20_days_for_spch(self):
        self.seed_sent_buy()
        s = qsc(shares=5, avg="100.00")
        d20, _ = self.go(s, QIO(qty=5), at(15, 35), n=20)
        self.assertEqual((d20["preflight"]["cycle_day"], d20["preflight"]["cycle_no"]), (20, 1))
        self.assertEqual(set(self.slots(d20)), {"A", "B", "S"})          # 20회차에도 A, B, 매도(S) 평소대로
        d21, _ = self.go(s, QIO(qty=5), at(15, 36), n=21)
        self.assertEqual((d21["preflight"]["cycle_day"], d21["preflight"]["cycle_no"]), (1, 2))   # 20회 다음날 = 새 1회차
        self.assertEqual(set(self.slots(d21)), {"A", "S"})              # 1회차: A 만 + 익절 기회
        d22, _ = self.go(s, QIO(qty=5), at(15, 37), n=22)
        self.assertEqual(d22["preflight"]["cycle_day"], 2)

    def test_cycle_len_setting_overrides_and_is_validated(self):
        from qt.core.common import Blocked
        self.assertEqual(load_strategy("spch", qsc()).cycle_len, 20)                       # 설정에 없어도 SPCH 기본 20
        self.assertEqual(load_strategy("spch", {**qsc(), "cycle_len": 10}).cycle_len, 10)
        self.assertEqual(load_strategy("qqqm", {"symbol": "QQQM", "params": {}}).cycle_len, 40)   # 다른 전략은 기본 40
        for bad in (0, 1, 251, "20", 20.5, True):
            with self.assertRaises(Blocked):
                load_strategy("spch", {**qsc(), "cycle_len": bad})

    def test_report_cycle_text_uses_20(self):
        from datetime import datetime
        from qt.core.common import NY
        from qt.report import cycle_view
        from qt.tests.test_core import CalSession
        self.seed_sent_buy("20261112")
        rows = journal.intents(self.db, "spch")
        text, of = cycle_view(load_strategy("spch", qsc()), qsc(), rows, datetime(2026, 11, 13, 17, 0, tzinfo=NY), CalSession())
        self.assertEqual(text, "[회차] 사이클 1 · 2회차 (2/20) - 2026-11-13 거래일 기준")

    # ---- 설정/지표 ----
    def test_fixed_qty_8_and_bad_qty_settings_blocked(self):
        from qt.core.common import Blocked
        from qt.core.types import Ctx
        from datetime import datetime as dt
        n = at(15, 35)
        ctx = Ctx(now_ny=n, session_open=n, session_close=n, cycle_no=1, cycle_day=2, shares=5, avg_cost=Decimal("100"),
                  ask=Decimal("100"), bid=Decimal("100"), last_price=Decimal("100"), ever_bought=True)
        plans = {p.slot: p for p in load_strategy("spch", qsc()).plan_orders(ctx)}
        self.assertEqual((plans["A"].qty, plans["B"].qty), (8, 8))
        for bad in (0, -1, 1001, "abc", 5.5, True):
            with self.assertRaises(Blocked):
                load_strategy("spch", qsc(a_qty=bad)).plan_orders(ctx)

    def test_live_a_order_amount_within_caps(self):
        journal.initialize(self.db)
        tr = FakeTransport()
        rep, _ = self.go(qsc(a_qty=7), QIO(rsi="53", qty=0), at(15, 35), live=True, tr=tr)
        self.assertEqual(self.slots(rep)["A"]["status"], "ACKED")      # 110 x 7 = $770 <= 한도 $850 (8주면 $880 으로 한도 초과)
        self.assertEqual(len(tr.calls), 1)

    def test_rsi_values(self):
        up = [Decimal(i) for i in range(1, 30)]
        self.assertEqual(rsi_wilder(up), 100)
        self.assertIsNone(rsi_wilder(up[:14]))
        alt = [Decimal(100 + (i % 2)) for i in range(40)]              # +1/-1 반복 -> 50 근처
        self.assertTrue(Decimal(45) < rsi_wilder(alt) < Decimal(55))
        rows = [{"dt": f"2026{m:02d}{d:02d}", "cur_prc": str(100 + (d % 3))} for m in (7, 8, 9, 10) for d in range(1, 29)]
        from datetime import date
        self.assertIsNotNone(compute_trend(rows, date(2026, 10, 29))["rsi14"])


if __name__ == "__main__":
    unittest.main()


class SpchTemplateTests(unittest.TestCase):
    def test_template_total_cap_and_qld_rules(self):
        self.assertEqual(CFG["max_total_invested_krw"], "100000000")
        self.assertEqual(CFG["params"]["fx_krw_per_usd"], "1400")
        self.assertEqual((CFG["symbol"], CFG["exchange"], CFG["enabled"], CFG["sell_enabled"]), ("SPCH", "AMEX", False, False))
        self.assertNotIn("stop_loss_enabled", CFG["params"])
