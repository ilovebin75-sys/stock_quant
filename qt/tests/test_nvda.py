"""NVDA 전략 = QQQM 규칙을 NVDA 종목에 적용 (qqqm.py 를 그대로 사용)."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


def nv(shares=0, **params):
    s = {**sc(shares, **params), "symbol": "NVDA"}
    if shares:
        s["initial_position"] = {"shares": shares, "avg_cost": "130.00"}
    return s, load_strategy("nvda", s)


class NvdaTests(Base):
    def run_nv(self, shares, now, session=None, **io):
        s, st = nv(shares)
        return self.run_(st=st, sc_=s, io=FakeIO(qty=shares, **io), tr=FakeTransport(), live=False, session=session, now=now)

    def test_loads_and_symbol(self):
        s, st = nv(0)
        self.assertEqual(st.symbol, "NVDA")

    def test_first_day_a_only_then_a_and_b_same_prices_as_qqqm_rule(self):
        rep = self.run_nv(0, at(15, 35), ask="134.00", last="134.00")
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}, {"A": "147.40"})            # 매도1호가 x 1.10
        self.db = self.db.with_name("n2.sqlite3")
        rep = self.run_nv(1, at(15, 35), session=FakeSession(2), ask="134.00", last="134.00", avg="130.00")
        self.assertEqual(sorted(o["slot"] for o in rep["orders"]), ["A", "B"])

    def test_no_a_outside_window(self):
        rep = self.run_nv(0, at(12, 0), ask="134.00", last="134.00")
        self.assertEqual([o["slot"] for o in rep["orders"]], [])


class NvdaMaxBuyTests(Base):
    def go(self, shares, ask, **p):
        s = {**sc(shares, **p), "symbol": "NVDA"}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "207.30"}
        st = load_strategy("nvda", s)
        return self.run_(st=st, sc_=s, io=FakeIO(qty=shares, ask=ask, last=ask, avg="207.30" if shares else None), tr=FakeTransport(),
                         live=False, session=FakeSession(2 if shares else 1), now=at(15, 35))

    def test_max_buy_240_buys_max_shares_within_limit(self):
        rep = self.go(0, "200.00", max_buy_usd="240")                  # LOC 220.00 -> 1주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})
        self.db = self.db.with_name("m2.sqlite3")
        rep = self.go(0, "100.00", max_buy_usd="240")                  # LOC 110.00 -> 2주 (220)
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 2})
        self.db = self.db.with_name("m3.sqlite3")
        rep = self.go(0, "230.00", max_buy_usd="240")                  # LOC 253.00 > 240 -> 주문 없음
        self.assertEqual(rep["orders"], [])

    def test_second_day_b_follows_cap_and_no_param_keeps_one_share(self):
        rep = self.go(13, "100.00", max_buy_usd="240")                 # A: 110 -> 2주, B: 평단 207.30-1=206.30 -> 1주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 2, "B": 1})
        self.db = self.db.with_name("m4.sqlite3")
        rep = self.go(0, "20.00")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})


if __name__ == "__main__":
    unittest.main()
