"""UPRO VIX 분할매수: SSO VIX 와 같은 로직, 종목만 UPRO."""
from decimal import Decimal

from qt.core.engine import run_strategy
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeSession, FakeTransport, at
from qt.tests.test_sso_vix import VIO, ctx_for, vc


def uc(shares=0, **params):
    c = {**vc(shares, **params), "symbol": "UPRO"}
    c["initial_position"] = {"shares": shares, "avg_cost": "100.00" if shares else "0"}          # 브로커 평단(100.00)과 장부 평단을 맞춘다
    return c


class UproVix(Base):
    def go(self, vix, shares=0, now=None, ask="100.00", live=False, tr=None):
        s = uc(shares)
        io = VIO(vix, qty=shares, ask=ask, last=ask, avg="100.00" if shares else None, cash="5000")
        return run_strategy(load_strategy("upro_vix", s), s, G, self.db, FakeSession(), io, now or at(15, 35), live=live,
                            transport=tr or FakeTransport(), arm_token=ARM if live else None)

    def test_label_and_symbol(self):
        st = load_strategy("upro_vix", uc())
        self.assertEqual((st.label, st.symbol), ("UPRO_VIX", "UPRO"))

    def test_tier1_buy_quantity(self):
        o = self.go(21)["orders"]
        self.assertEqual([(x["slot"], x["qty"], x["price"]) for x in o], [("T1", 6, "103.00")])      # 1,000,000 / (100 x 1450) = 6.9 -> 6

    def test_vix_30_buys_once_and_consumes_tiers(self):
        self.assertEqual([x["slot"] for x in self.go(31)["orders"]], ["T3"])

    def test_exit_at_or_below_15(self):
        o = self.go(14.9, shares=6)["orders"]
        self.assertEqual([(x["slot"], x["qty"]) for x in o], [("X", 6)])

    def test_strategy_ids_are_independent(self):
        st = load_strategy("upro_vix", uc())
        rows = [{"slot": "T1", "side": "BUY", "state": "FILLED", "filled_qty": 6, "trading_day": "20261110"}]
        self.assertEqual([p.slot for p in st.plan_orders(ctx_for(26, shares=6, rows=rows, ask="100", bid="99.98"))], ["T2"])
