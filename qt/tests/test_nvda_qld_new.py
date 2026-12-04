"""nvda_qld_new: nvda_qld 규칙 + MACD 골든크로스일 때만 A/B 매수."""
import unittest
from decimal import Decimal as D

from qt.strategies import load_strategy
from qt.tests.test_core import Base, FakeIO, FakeSession, FakeTransport, at, sc


class TIO(FakeIO):
    def __init__(self, macd, sig, **kw):
        super().__init__(**kw)
        self.macd, self.sig = macd, sig

    def trend(self, strategy):
        return {"closes": [], "macd": None if self.macd is None else D(self.macd), "macd_signal": None if self.sig is None else D(self.sig)}


class NvdaQldNewTests(Base):
    def go(self, shares, macd, sig, h=15, m=35, **p):
        s = {**sc(shares, max_buy_usd="250", **p), "symbol": "NVDA", "cycle_len": 20}
        if shares:
            s["initial_position"] = {"shares": shares, "avg_cost": "180.00"}
        st = load_strategy("nvda_qld_new", s)
        io = TIO(macd, sig, qty=shares, ask="170.00", last="170.00", avg="180.00" if shares else None)
        return st, self.run_(st=st, sc_=s, io=io, tr=FakeTransport(), live=False, session=FakeSession(2 if shares else 1), now=at(h, m))

    def slots(self, rep):
        return {o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}

    def test_label(self):
        st, _ = self.go(0, "0.5", "0.3")
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("NVDA_QLD_NEW", "NVDA", 20))

    def test_first_entry_golden(self):
        _, rep = self.go(0, "0.5", "0.3")
        self.assertEqual(self.slots(rep), {"A": 1})

    def test_first_entry_dead_waits(self):
        _, rep = self.go(0, "0.3", "0.5")
        self.assertEqual(self.slots(rep), {})
        self.assertTrue(any(x.get("signal") == "NVDA_NEW_WAIT_MACD" for x in rep["signals"]), rep["signals"])

    def test_later_round_golden_has_a_and_b(self):
        _, rep = self.go(5, "0.5", "0.3")
        self.assertEqual(self.slots(rep), {"A": 1, "B": 1})

    def test_later_round_dead_no_buy(self):
        _, rep = self.go(5, "0.3", "0.5")
        self.assertEqual(self.slots(rep), {})

    def test_no_data_no_buy(self):
        _, rep = self.go(5, None, None)
        self.assertEqual(self.slots(rep), {})

    def test_gate_off_behaves_like_nvda_qld(self):
        _, rep = self.go(5, "0.3", "0.5", macd_gate=False)
        self.assertEqual(self.slots(rep), {"A": 1, "B": 1})

    def test_morning_b_blocked_when_dead(self):
        _, rep = self.go(5, "0.3", "0.5", h=9, m=50)
        self.assertEqual(self.slots(rep), {})


if __name__ == "__main__":
    unittest.main()
