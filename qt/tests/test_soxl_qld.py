"""soxl_qld: spcx_qld(QLD 규칙) 와 같은 규칙, 종목만 SOXL."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


class SpxlQldTests(Base):
    def go(self, shares, ask, **p):
        s = {**sc(shares, first_entry_macd_gate=False, **p), "symbol": "SOXL", "cycle_len": 20}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "120.00"}
        st = load_strategy("soxl_qld", s)
        io = FakeIO(qty=shares, ask=ask, last=ask, avg="120.00" if shares else None)
        return st, self.run_(st=st, sc_=s, io=io, tr=FakeTransport(), live=False, session=FakeSession(2 if shares else 1), now=at(15, 35))

    def test_label_symbol_cycle(self):
        st, _ = self.go(0, "20.00", order_budget_krw="250000", fx_krw_per_usd="1400")
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("SOXL_QLD", "SOXL", 20))

    def test_first_entry_with_cap(self):
        _, rep = self.go(0, "20.00", order_budget_krw="250000", fx_krw_per_usd="1400")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 8})

    def test_second_day_has_a_and_b(self):
        _, rep = self.go(5, "20.00", order_budget_krw="250000", fx_krw_per_usd="1400")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 8, "B": 1})


if __name__ == "__main__":
    unittest.main()
