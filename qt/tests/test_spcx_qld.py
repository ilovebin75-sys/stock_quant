"""SPCX 개별 종목 전략(spcx_qld): QLD 규칙 + 한도 수량 + 처음 진입 조건 없음 + 조기폐장 당김."""
import unittest

from qt.core.common import Blocked
from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc
from qt.tests.test_early_close import EarlySession


class SpcxQldTests(Base):
    def go(self, shares, ask, now=None, session=None, **p):
        s = {**sc(shares, **p), "symbol": "SPCX", "cycle_len": 20}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "120.00"}
        st = load_strategy("spcx_qld", s)
        io = FakeIO(qty=shares, ask=ask, last=ask, avg="120.00" if shares else None)
        return self.run_(st=st, sc_=s, io=io, tr=FakeTransport(), live=False, session=session or FakeSession(2 if shares else 1), now=now or at(15, 35))

    def test_cycle_and_label(self):
        s = {**sc(0), "symbol": "SPCX"}
        st = load_strategy("spcx_qld", s)
        self.assertEqual((st.symbol, st.cycle_len), ("SPCX", 20))

    def test_first_entry_without_gate_and_cap(self):
        rep = self.go(0, "127.00", max_buy_usd="150")                  # LOC 139.70 -> 1주, MACD/RSI 없이도 진입
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})
        self.db = self.db.with_name("a.sqlite3")
        rep = self.go(0, "137.00", max_buy_usd="150")                  # LOC 150.70 > 150 -> 주문 없음
        self.assertEqual(rep["orders"], [])

    def test_second_day_has_b(self):
        rep = self.go(5, "100.00", max_buy_usd="150")                  # A: 110 -> 1주, B: 평단120-1=119 -> 1주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 1, "B": 1})

    def test_no_cap_param_uses_fixed_qty_and_bad_cap_blocked(self):
        rep = self.go(0, "50.00")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 5})   # QLD 규칙의 기본 5주
        self.db = self.db.with_name("b.sqlite3")
        with self.assertRaises(Blocked):
            self.go(0, "50.00", max_buy_usd="0")

    def test_early_close_window(self):
        rep = self.go(0, "100.00", now=at(12, 35), session=EarlySession(1), max_buy_usd="150")
        self.assertEqual([o["slot"] for o in rep["orders"]], ["A"])
        self.db = self.db.with_name("c.sqlite3")
        rep = self.go(0, "100.00", now=at(15, 35), session=FakeSession(1), max_buy_usd="150")
        self.assertEqual([o["slot"] for o in rep["orders"]], ["A"])

    def test_take_profit_30pct_20pct_and_gate_switch(self):
        rep = self.go(10, "100.00", now=at(10, 0), session=FakeSession(2), max_buy_usd="150")
        s = [o for o in rep["orders"] if o["slot"] == "S"]
        self.assertEqual((len(s), s[0]["qty"], s[0]["price"]), (1, 2, "156.00"))     # 120 x 1.30, 10주의 20%
        self.db = self.db.with_name("d.sqlite3")
        rep = self.go(0, "100.00", first_entry_gate=True, max_buy_usd="150")          # 조건을 켜면 MACD/RSI 데이터 없이는 진입 안 함
        self.assertEqual([o["slot"] for o in rep["orders"]], [])


if __name__ == "__main__":
    unittest.main()
