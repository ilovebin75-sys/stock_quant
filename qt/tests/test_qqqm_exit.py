"""QQQM/NVDA/ANT 전량 청산(SPCX 와 같은 규칙). 기본 켜짐, params.exit_enabled=false 로 끔."""
from decimal import Decimal

from qt.core import journal
from qt.core.engine import run_strategy
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeSession, FakeTransport, at, sc
from qt.tests.test_schd_exit import UP
from qt.tests.test_spcx_exit import CTransport, TIO, hist


class QqqmExit(Base):
    def cfg(self, **params):
        return {**sc(10, **params), "sell_enabled": True, "initial_position": {"shares": 10, "avg_cost": "120.00"}}

    def seed(self, sid, slot, side, qty, price, no):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id=sid, symbol="QQQM", trading_day="20261111",
                            plan=OrderPlan(slot, side, qty, "LIMIT", Decimal(price), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no=no, expect=("UNKNOWN",))

    def io(self, sid, ask="45.00"):
        self.seed(sid, "S", "SELL", 2, "150.00", "000000201")
        self.seed(sid, "B", "BUY", 1, "119.00", "000000202")
        return TIO(UP, qty=10, ask=ask, last=ask, avg="120.00", open_orders=2, sellable=8, cash="5000",
                   rows=[hist("000000201", "SELL", 2), hist("000000202", "BUY", 1)])

    def go(self, sid, io, tr, c, live=True):
        for r in io.rows:
            r["stk_cd"] = "QQQM"
        st = load_strategy(sid, c)
        return run_strategy(st, c, G, self.db, FakeSession(2), io, at(15, 35), live=live, transport=tr,
                            arm_token=ARM if live else None)

    def states(self, sid):
        return {it["slot"]: it["state"] for it in journal.intents(self.db, sid)}

    def test_qqqm_cancels_then_sells_all_by_default(self):
        io = self.io("qqqm"); tr = CTransport(io)
        rep = self.go("qqqm", io, tr, self.cfg())
        self.assertEqual(sorted(tr.cancels), ["000000201", "000000202"])
        self.assertEqual(self.states("qqqm"), {"S": "CANCELLED", "B": "CANCELLED", "X": "ACKED"})
        x = [o for o in rep["orders"] if o.get("slot") == "X"][0]
        self.assertEqual((x["qty"], x["price"]), (10, "43.63"))

    def test_qqqm_not_triggered_keeps_orders(self):
        io = self.io("qqqm", ask="52.00"); tr = CTransport(io)
        self.go("qqqm", io, tr, self.cfg())
        self.assertEqual(tr.cancels, [])

    def test_qqqm_exit_can_be_turned_off(self):
        io = self.io("qqqm"); tr = CTransport(io)
        self.go("qqqm", io, tr, self.cfg(exit_enabled=False))
        self.assertEqual(tr.cancels, [])

    def test_nvda_and_ant_default_on_and_can_be_turned_off(self):
        for sid in ("nvda", "ant"):
            self.db = self.db.with_name(sid + "_on.sqlite3")
            io = self.io(sid); tr = CTransport(io)
            self.go(sid, io, tr, {**self.cfg(), "symbol": "QQQM"})
            self.assertEqual(len(tr.cancels), 2, sid)
            self.db = self.db.with_name(sid + "_off.sqlite3")
            io = self.io(sid); tr = CTransport(io)
            self.go(sid, io, tr, {**self.cfg(exit_enabled=False), "symbol": "QQQM"})
            self.assertEqual(tr.cancels, [], sid)

    def test_dry_run_sends_nothing(self):
        io = self.io("qqqm"); tr = CTransport(io)
        rep = self.go("qqqm", io, tr, self.cfg(), live=False)
        self.assertEqual((tr.cancels, rep["broker_orders_sent"], self.states("qqqm")), ([], 0, {"S": "ACKED", "B": "ACKED"}))
