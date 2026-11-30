"""SCHD: 앱에서 직접 매수·매도해도 자동매매가 멈추지 않는지 (공통 엔진 옵션 allow_manual_open_orders, avg_rebase)."""
from qt.core import journal
from qt.core.engine import run_strategy
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import G, Base, FakeTransport, at
from qt.tests.test_qld import QSession
from qt.tests.test_schd import SIO, ssc, wave
from decimal import Decimal

ON = {"auto_rebase_manual_sell": True, "auto_rebase_manual_buy": True,
      "auto_rebase_allow_open_orders": True, "allow_manual_open_orders": True}


def row(side, qty, day="20261110", no="000077777", price="34.50"):
    return {"ord_dt": day, "ord_no": no, "stk_cd": "SCHD", "slby_tp_nm": side,
            "ord_qty": str(qty), "cntr_qty": str(qty), "ord_remnq": "0", "cntr_uv": price}


class NoStop(Base):
    def go(self, s, io, now=None):
        return run_strategy(load_strategy("schd", s), s, G, self.db, QSession(1), io, now or at(10, 0), live=False,
                            transport=FakeTransport(), arm_token=None)

    def s(self, on=True):
        return {**ssc(shares=23, avg="34.18"), **(ON if on else {})}

    def test_app_buy_order_still_open_does_not_stop(self):
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="34.18", open_orders=1))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        old = self.go(self.s(on=False), SIO(wave(), qty=23, avg="34.18", open_orders=1))
        self.assertEqual(old["status"], "BLOCKED")                      # 옵션 없으면 예전처럼 멈춤
        self.assertIn("OPEN_ORDER_COUNT_MISMATCH", old["reason"])

    def test_app_sell_order_still_open_does_not_stop(self):
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="34.18", open_orders=1, sellable=18))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)

    def test_sellable_above_holdings_still_blocks(self):
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="34.18", sellable=25))
        self.assertEqual(rep["status"], "BLOCKED")                      # 말이 안 되는 값은 여전히 차단

    def test_program_open_order_fewer_than_journal_still_blocks(self):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="schd", symbol="SCHD", trading_day="20261111",
                            plan=OrderPlan("O", "BUY", 1, "LIMIT", Decimal("35"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000055555", expect=("UNKNOWN",))
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="34.18", open_orders=0))
        self.assertEqual(rep["status"], "BLOCKED")                      # 프로그램 주문이 사라진 건 여전히 확인 필요

    def test_same_qty_buy_and_sell_in_app_rebases_avg(self):
        rows = [row("매수", 5, no="000070001", price="30.00"), row("매도", 5, no="000070002", price="36.00")]
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="33.20", rows=rows))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertIn("수동 매수·매도 감지", rep["notes"][0])
        rb = journal.last_rebase(self.db, "schd")
        self.assertEqual((rb["shares"], rb["avg_cost"]), (23, "33.20"))

    def test_avg_change_without_app_trades_still_blocks(self):
        rep = self.go(self.s(), SIO(wave(), qty=23, avg="33.20"))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("AVG_COST_DIVERGES", rep["reason"])

    def test_app_buy_and_sell_still_reflected(self):
        buy = self.go(self.s(), SIO(wave(), qty=25, avg="34.20", rows=[row("매수", 2, no="000070003")]))
        self.assertIn("수동 매수 감지", buy["notes"][0])
        sell = self.go(self.s(), SIO(wave(), qty=20, avg="34.20", rows=[row("매수", 2, no="000070003"),
                                                                      row("매도", 5, day="20261111", no="000070004")]),
                       at(10, 5))
        self.assertNotEqual(sell["status"], "BLOCKED", sell)
        self.assertEqual(journal.last_rebase(self.db, "schd")["shares"], 20)


if __name__ == "__main__":
    import unittest
    unittest.main()
