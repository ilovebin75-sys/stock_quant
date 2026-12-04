"""nvda_qld: spcx_qld(QLD 규칙) 와 같은 규칙, 종목만 NVDA."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


class NvdaQldTests(Base):
    def go(self, shares, ask, **p):
        s = {**sc(shares, **p), "symbol": "NVDA", "cycle_len": 20}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "180.00"}
        st = load_strategy("nvda_qld", s)
        io = FakeIO(qty=shares, ask=ask, last=ask, avg="180.00" if shares else None)
        return st, self.run_(st=st, sc_=s, io=io, tr=FakeTransport(), live=False, session=FakeSession(2 if shares else 1), now=at(15, 35))

    def test_label_symbol_cycle(self):
        st, _ = self.go(0, "100.00", max_buy_usd="250")
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("NVDA_QLD", "NVDA", 20))

    def test_first_entry_with_cap(self):
        _, rep = self.go(0, "170.00", max_buy_usd="250")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 1})

    def test_second_day_has_a_and_b(self):
        _, rep = self.go(5, "170.00", max_buy_usd="250")
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 1, "B": 1})


if __name__ == "__main__":
    unittest.main()
