"""조기폐장일(13:00 NY 폐장): 매수 시간대(15:30~15:50)가 폐장 30분 전~10분 전(12:30~12:50)으로 당겨지고, 정상일은 그대로."""
import unittest

from qt.core.engine import run_strategy
from qt.strategies import load_strategy
from qt.tests.test_core import G, Base, FakeSession, at
from qt.tests.test_tqqq_pro import PIO, cfg


class EarlySession(FakeSession):
    def info(self, ny, first):
        r = super().info(ny, first)
        if r["is_session"]:
            r["close"] = ny.replace(hour=13, minute=0, second=0, microsecond=0)
        return r


class EarlyCloseTests(Base):
    def go(self, sess, now, sid="tqqq_pro"):
        s = cfg(sid, 0, "0")
        return run_strategy(load_strategy(sid, s), s, G, self.db, sess, PIO(bull=True, qty=0), now)

    def slots(self, rep):
        return [o["slot"] for o in rep.get("orders", [])]

    def test_early_close_window_shifted(self):
        self.assertEqual(self.slots(self.go(EarlySession(2), at(12, 35))), ["A"])

    def test_early_close_before_and_after_window(self):
        self.assertEqual(self.slots(self.go(EarlySession(2), at(12, 10))), [])
        self.db = self.db.with_name("b.sqlite3")
        self.assertEqual(self.slots(self.go(EarlySession(2), at(12, 55))), [])

    def test_early_close_old_time_is_after_close(self):
        self.assertEqual(self.go(EarlySession(2), at(15, 35)).get("reason"), "OUTSIDE_REGULAR_SESSION")

    def test_normal_day_unchanged(self):
        self.assertEqual(self.slots(self.go(FakeSession(2), at(15, 35))), ["A"])
        self.db = self.db.with_name("c.sqlite3")
        self.assertEqual(self.slots(self.go(FakeSession(2), at(12, 35))), [])

    def test_qqqm_early_close(self):
        from qt.tests.test_core import qqqm, FakeIO
        rep = run_strategy(qqqm(), __import__("qt.tests.test_core", fromlist=["sc"]).sc(), G, self.db, EarlySession(2), FakeIO(), at(12, 35))
        self.assertIn("A", [o["slot"] for o in rep.get("orders", [])])


if __name__ == "__main__":
    unittest.main()
