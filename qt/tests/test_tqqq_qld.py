"""tqqq_qld: spcx_qld(QLD 규칙) + 원화 주문 예산(order_budget_krw)."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


class TqqqQldTests(Base):
    def go(self, shares, ask, **p):
        s = {**sc(shares, **p), "symbol": "TQQQ", "cycle_len": 20}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "120.00"}
        st = load_strategy("tqqq_qld", s)
        io = FakeIO(qty=shares, ask=ask, last=ask, avg="120.00" if shares else None)
        return st, self.run_(st=st, sc_=s, io=io, tr=FakeTransport(), live=False, session=FakeSession(2 if shares else 1), now=at(15, 35))

    def test_label_symbol_cycle(self):
        st, _ = self.go(0, "50.00", order_budget_krw="250000")
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("TQQQ_QLD", "TQQQ", 20))

    def test_budget_krw_max_shares(self):
        _, rep = self.go(0, "50.00", order_budget_krw="250000", fx_krw_per_usd="1400")    # LOC 55 -> 77,000원 -> 3주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 3})

    def test_second_day_a_and_b_by_budget(self):
        _, rep = self.go(5, "50.00", order_budget_krw="250000", fx_krw_per_usd="1400")    # A 55 -> 3주, B 평단120-1=119 -> 1주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 3, "B": 1})

    def test_budget_below_one_share_no_order(self):
        _, rep = self.go(0, "50.00", order_budget_krw="50000", fx_krw_per_usd="1400")     # 77,000원 > 5만원
        self.assertEqual([(o["slot"], o["status"]) for o in rep["orders"]], [("A", "SKIPPED_BUDGET_BELOW_ONE_SHARE")])   # 주문 없이 알림만

    def test_no_budget_uses_fixed_qty(self):
        _, rep = self.go(0, "50.00")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 5})


if __name__ == "__main__":
    unittest.main()
