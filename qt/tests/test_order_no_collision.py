"""[2026-12-08] 키움 주문번호는 날짜마다 다시 매겨진다. 날짜가 다른 같은 번호를 중복으로 오인해 정상 주문이 UNKNOWN 으로 멈추던 사고 재발 방지.
사고: K2 qld 12/7 S(매도 35주) 접수번호 000035019 가 12/2 매수 주문번호와 같아 UNKNOWN -> 전략 40분 정지, 자동 연결도 막힘."""
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from qt.core import engine, journal, sweep
from qt.core.common import NY
from qt.core.types import OrderPlan

NO = "000035019"


def krow(no, qty, filled, dt, side, sym="QLD"):
    return {"stk_cd": sym, "ord_no": no, "ord_dt": dt, "slby_tp_nm": side, "ord_qty": str(qty), "cntr_qty": str(filled),
            "cntr_uv": "0", "ord_remnq": str(qty - filled), "cncl_qty": "0"}


class FakeIO:
    def __init__(self, rows):
        self.rows = rows

    def orders(self, st):
        return [r for r in self.rows if r["stk_cd"] == st.symbol]

    def snapshot(self, st, sc):
        return SimpleNamespace(open_orders=1)        # 장 끝난 옛 주문을 이번 테스트에서 건드리지 않게 미체결이 있는 것으로 둔다


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "j.sqlite3")
        journal.initialize(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, sid, day, slot, qty, state, no=None, side="BUY"):
        key = journal.reserve(self.db, strategy_id=sid, symbol="QLD", trading_day=day,
                              plan=OrderPlan(slot, side, qty, "LIMIT", Decimal("82.88")))
        journal.set_state(self.db, key, state, broker_order_no=no)
        return key

    def get(self, key):
        return next(x for x in journal.intents(self.db) if x["intent_key"] == key)


class DupCheckTests(Base):
    def test_same_number_other_day_is_not_duplicate(self):
        self.add("qld", "20261202", "A", 5, "ACKED", NO)
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        self.assertFalse(engine._dup_order_no(self.db, cur, "20261207", NO))

    def test_same_number_same_day_other_intent_is_duplicate(self):
        self.add("qld", "20261207", "A", 4, "ACKED", NO)
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        self.assertTrue(engine._dup_order_no(self.db, cur, "20261207", NO))

    def test_other_strategy_same_day_same_number_is_duplicate(self):
        self.add("tqqq_qld", "20261207", "S", 19, "ACKED", NO, "SELL")
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        self.assertTrue(engine._dup_order_no(self.db, cur, "20261207", NO))


class ReconcileLinkTests(Base):
    st = SimpleNamespace(strategy_id="qld", symbol="QLD", history_start="20261201")
    now = datetime(2026, 12, 7, 10, 0, tzinfo=NY)

    def test_unknown_links_despite_old_day_same_number(self):
        self.add("qld", "20261202", "A", 5, "ACKED", NO)
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        io = FakeIO([krow(NO, 5, 0, "20261202", "매수"), krow(NO, 35, 0, "20261207", "매도")])
        engine.reconcile(self.db, io, self.st, {}, self.now)
        got = self.get(cur)
        self.assertEqual((got["state"], got["broker_order_no"]), ("ACKED", NO))

    def test_unknown_not_linked_to_same_day_number_owned_by_other(self):
        self.add("qld", "20261207", "A", 35, "ACKED", NO, "SELL")
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        io = FakeIO([krow(NO, 35, 0, "20261207", "매도")])
        engine.reconcile(self.db, io, self.st, {}, self.now)
        self.assertEqual(self.get(cur)["state"], "UNKNOWN")


class SweepLinkTests(Base):
    now = datetime(2026, 12, 7, 20, 0, tzinfo=NY)

    def test_sweep_links_despite_old_day_same_number(self):
        self.add("qld", "20261202", "A", 5, "ACKED", NO)
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        hist = {"QLD": [krow(NO, 5, 0, "20261202", "매수"), krow(NO, 35, 0, "20261207", "매도")]}
        plans, warns = sweep.plan_unknown([self.get(cur)], hist, journal.intents(self.db), self.now)
        self.assertEqual([(p["kind"], p["no"]) for p in plans], [("unknown_link", NO)])
        self.assertEqual(warns, [])

    def test_sweep_does_not_link_number_already_used_same_day(self):
        self.add("qld", "20261207", "A", 35, "ACKED", NO, "SELL")
        cur = self.add("qld", "20261207", "S", 35, "UNKNOWN", None, "SELL")
        hist = {"QLD": [krow(NO, 35, 0, "20261207", "매도")]}
        plans, _ = sweep.plan_unknown([self.get(cur)], hist, journal.intents(self.db),
                                      datetime(2026, 12, 7, 12, 0, tzinfo=NY))
        self.assertEqual([p for p in plans if p["kind"] == "unknown_link"], [])


if __name__ == "__main__":
    unittest.main()
