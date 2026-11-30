"""SCHD 청산 규칙: 폐장 30분 전 EMA20>EMA60 이고 현재가<EMA20 이면 전량 매도 -> 회차 0, 이후 처음 나오는 크로스(골든/데드)부터 재시작."""
import unittest
from datetime import date, timedelta
from decimal import Decimal

from qt.core.common import Blocked
from qt.core.engine import run_strategy
from qt.strategies import load_strategy
from qt.strategies.schd import journal_sell_days, replay
from qt.tests.test_core import ARM, G, Base, FakeTransport, at
from qt.tests.test_qld import QSession
from qt.tests.test_schd import SIO, F, D, ssc


def series(start, step, n=300, last=date(2026, 11, 10)):
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    return [(x.strftime("%Y%m%d"), Decimal(str(round(start + step * i, 4)))) for i, x in enumerate(days)]


UP = series(20, 0.1)          # 꾸준히 상승 -> EMA20 > EMA60, 마지막 종가 49.9
DOWN = series(60, -0.1)       # 꾸준히 하락 -> EMA20 < EMA60


class Exit(Base):
    def go(self, s, io, now, live=False, sell_ok=False):
        s = {**s, "sell_enabled": sell_ok}
        return run_strategy(load_strategy("schd", s), s, G, self.db, QSession(1), io, now, live=live,
                            transport=FakeTransport(), arm_token=ARM if live else None)

    def sc(self):
        return ssc(shares=23, avg="34.18", history_start=UP[0][0])

    def io(self, closes, ask):
        return SIO(closes, ask=ask, last=ask, qty=23, avg="34.18")

    def test_sells_all_when_bull_ema_and_price_below_ema20(self):
        rep = self.go(self.sc(), self.io(UP, "45.00"), at(15, 35))
        x = {o["slot"]: o for o in rep["orders"]}["X"]
        self.assertEqual((x["type"], x["qty"], x["price"]), ("LIMIT", 23, "43.63"))        # bid(44.98) x 0.97
        self.assertEqual(rep["signals"][0]["signal"], "SCHD_EXIT_TRIGGERED")

    def test_no_sell_when_price_above_ema20(self):
        rep = self.go(self.sc(), self.io(UP, "52.00"), at(15, 35))
        self.assertEqual([o["slot"] for o in rep["orders"]], [])
        self.assertEqual(rep["signals"][0]["signal"], "SCHD_EXIT_NOT_TRIGGERED")

    def test_no_sell_when_ema20_below_ema60(self):
        rep = self.go(self.sc(), self.io(DOWN, "40.00"), at(15, 35))
        self.assertEqual([o["slot"] for o in rep["orders"]], [])

    def test_only_in_window_before_close(self):
        for t in ((15, 10), (15, 55), (10, 0)):
            rep = self.go(self.sc(), self.io(UP, "45.00"), at(*t))
            self.assertNotIn("X", [o["slot"] for o in rep["orders"]], t)

    def test_no_shares_no_sell(self):
        s = ssc(shares=0, history_start=UP[0][0])
        rep = self.go(s, SIO(UP, ask="45.00", last="45.00", qty=0), at(15, 35))
        self.assertEqual([o["slot"] for o in rep["orders"]], [])

    def test_exit_disabled_param(self):
        s = {**self.sc(), "params": {**self.sc()["params"], "exit_enabled": False}}
        rep = self.go(s, self.io(UP, "45.00"), at(15, 35))
        self.assertEqual([o["slot"] for o in rep["orders"]], [])

    def test_live_sell_blocked_by_config_unless_sell_enabled(self):
        rep = self.go(self.sc(), self.io(UP, "45.00"), at(15, 35), live=True, sell_ok=False)
        self.assertEqual(rep["broker_orders_sent"], 0)
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")
        rep = self.go(self.sc(), self.io(UP, "45.00"), at(15, 35), live=True, sell_ok=True)
        self.assertEqual(rep["broker_orders_sent"], 1, rep)

    def test_early_close_window_shifts(self):
        class Early(QSession):
            def info(self, ny, first):
                r = super().info(ny, first); r["close"] = ny.replace(hour=13, minute=0, second=0, microsecond=0); return r
        s = {**self.sc(), "sell_enabled": False}
        run = lambda h, m: run_strategy(load_strategy("schd", s), s, G, self.db, Early(1), self.io(UP, "45.00"), at(h, m),
                                        live=False, transport=FakeTransport(), arm_token=None)
        self.assertIn("X", [o["slot"] for o in run(12, 35)["orders"]])
        self.assertNotIn("X", [o["slot"] for o in run(15, 35)["orders"]])

    def test_bad_exit_param_blocked(self):
        s = {**self.sc(), "params": {**self.sc()["params"], "exit_ema_fast": 1}}
        with self.assertRaises(Blocked):                                    # 설정 오타는 조용히 넘기지 않고 차단
            self.go(s, self.io(UP, "45.00"), at(15, 35))


class RestartAfterSell(unittest.TestCase):
    def rp(self, golden, sell_days=(), filled=()):
        return replay(D[:len(golden)], F(*golden), D[0], lambda d: d in set(filled), sell_days=set(sell_days))

    def test_sell_resets_to_zero_then_waits_for_any_next_cross(self):
        g = [False, True, True, True, True, True, True, False, False]       # D1 골든크로스 시작, D7 데드크로스
        base = self.rp(g)
        self.assertTrue(base["started"])
        st = self.rp(g[:6], sell_days=[D[3]])                                # D3 매도 -> 이후 크로스 없음
        self.assertEqual((st["started"], st["n"], st["next_qty"], st["last_sell"]), (False, 0, 0, D[3]))
        st = self.rp(g, sell_days=[D[3]])                                    # D7 데드크로스가 처음 나오는 크로스 -> 1회차(데드 1주)
        self.assertEqual((st["started"], st["golden"], st["n"], st["next_qty"], st["regime_day"]), (True, False, 1, 1, D[7]))

    def test_golden_cross_after_sell_restarts_with_8(self):
        g = [False, True, True, False, False, True]                          # D1 골든 시작, D2 매도, D3 데드크로스 재시작 후 D5 골든
        st = self.rp(g, sell_days=[D[2]])
        self.assertEqual((st["started"], st["golden"], st["n"], st["next_qty"]), (True, True, 1, 8))

    def test_cross_on_sell_day_itself_is_not_counted(self):
        g = [False, True, False, False]
        st = self.rp(g, sell_days=[D[2]])                                    # 매도일 D2 의 크로스는 무시, 이후 크로스 없음
        self.assertFalse(st["started"])

    def test_sell_without_cross_ignored_before_history_start(self):
        st = replay(D[:5], F(False, True, True, True, True), D[3], lambda d: False, sell_days={D[1]})
        self.assertIsNone(st["last_sell"])

    def test_journal_sell_days_only_filled_x_sells(self):
        rows = [{"slot": "X", "side": "SELL", "filled_qty": 23, "trading_day": "20261112"},
                {"slot": "X", "side": "SELL", "filled_qty": 0, "trading_day": "20261113"},
                {"slot": "O", "side": "BUY", "filled_qty": 1, "trading_day": "20261114"}]
        self.assertEqual(journal_sell_days(rows), {"20261112"})


if __name__ == "__main__":
    unittest.main()
