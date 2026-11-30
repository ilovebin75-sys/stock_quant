"""ANT 전략 = QQQM 규칙을 ANT 종목에 적용 (qqqm.py 를 그대로 사용)."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


def nv(shares=0, **params):
    s = {**sc(shares, **params), "symbol": "ANT"}
    if shares:
        s["initial_position"] = {"shares": shares, "avg_cost": "95.00"}
    return s, load_strategy("ant", s)


class NvdaTests(Base):
    def run_nv(self, shares, now, session=None, **io):
        s, st = nv(shares)
        return self.run_(st=st, sc_=s, io=FakeIO(qty=shares, **io), tr=FakeTransport(), live=False, session=session, now=now)

    def test_loads_and_symbol(self):
        s, st = nv(0)
        self.assertEqual(st.symbol, "ANT")

    def test_first_day_a_only_then_a_and_b_same_prices_as_qqqm_rule(self):
        rep = self.run_nv(0, at(15, 35), ask="97.00", last="97.00")
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}, {"A": "106.70"})            # 매도1호가 x 1.10
        self.db = self.db.with_name("n2.sqlite3")
        rep = self.run_nv(1, at(15, 35), session=FakeSession(2), ask="97.00", last="97.00", avg="95.00")
        self.assertEqual(sorted(o["slot"] for o in rep["orders"]), ["A", "B"])

    def test_no_a_outside_window(self):
        rep = self.run_nv(0, at(12, 0), ask="97.00", last="97.00")
        self.assertEqual([o["slot"] for o in rep["orders"]], [])


if __name__ == "__main__":
    unittest.main()


class AntMaxBuyTests(Base):
    def go(self, shares, ask, now=None, **p):
        s = {**sc(shares, **p), "symbol": "ANT"}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "95.00"}
        st = load_strategy("ant", s)
        return self.run_(st=st, sc_=s, io=FakeIO(qty=shares, ask=ask, last=ask, avg="95.00" if shares else None), tr=FakeTransport(),
                         live=False, session=FakeSession(2 if shares else 1), now=now or at(15, 35))

    def test_max_buy_150_uses_limit_price(self):
        rep = self.go(0, "97.00", max_buy_usd="150")                   # LOC 106.70 -> 1주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})
        self.db = self.db.with_name("m2.sqlite3")
        rep = self.go(0, "60.00", max_buy_usd="150")                   # LOC 66.00 -> 2주 (132)
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 2})
        self.db = self.db.with_name("m3.sqlite3")
        rep = self.go(0, "20.00", max_buy_usd="150")                   # LOC 22.00 -> 6주 (132)
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 6})

    def test_too_expensive_no_order_and_b_follows_cap(self):
        rep = self.go(0, "140.00", max_buy_usd="150")                  # LOC 154 > 150 -> 주문 없음
        self.assertEqual(rep["orders"], [])
        self.db = self.db.with_name("m4.sqlite3")
        rep = self.go(5, "40.00", max_buy_usd="150")                   # A: 44 -> 3주, B: 평단95-1=94 -> 1주
        q = {o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}
        self.assertEqual(q, {"A": 3, "B": 1})

    def test_no_param_keeps_fixed_qty_and_bad_param_blocked(self):
        rep = self.go(0, "20.00")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})
        self.db = self.db.with_name("m5.sqlite3")
        from qt.core.common import Blocked
        with self.assertRaises(Blocked):                               # 잘못된 한도는 주문 전에 차단 (qqqm 수량 검증과 같은 방식)
            self.go(0, "20.00", max_buy_usd="0")
