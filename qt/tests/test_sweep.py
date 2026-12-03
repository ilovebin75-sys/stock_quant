import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from qt.core import journal, sweep
from qt.core.common import NY
from qt.core.types import OrderPlan


class FakeIO:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.calls = rows or [], fail, []

    def orders(self, st):
        self.calls.append((st.symbol, st.history_start))
        if self.fail:
            raise RuntimeError("down")
        return [r for r in self.rows if r["stk_cd"] == st.symbol]


def row(no, qty, filled, dt="20261203", side="매수", sym="ANT", px="97.9"):
    return {"stk_cd": sym, "ord_no": no, "ord_dt": dt, "slby_tp_nm": side, "ord_qty": str(qty),
            "cntr_qty": str(filled), "cntr_uv": px if filled else "0"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "j.sqlite3")
        journal.initialize(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, sid, day, slot, qty, state, no=None, side="BUY", sym="ANT"):
        key = journal.reserve(self.db, strategy_id=sid, symbol=sym, trading_day=day,
                              plan=OrderPlan(slot, side, qty, "LIMIT", Decimal("97.92")))
        journal.set_state(self.db, key, state, broker_order_no=no)
        return key

    def get(self, key):
        return next(x for x in journal.intents(self.db) if x["intent_key"] == key)


AFTER = datetime(2026, 12, 4, 5, 30, tzinfo=NY)        # 12/4 NY 05:30 (12/3 거래일은 끝난 뒤)
SAME_DAY_OPEN = datetime(2026, 12, 3, 15, 0, tzinfo=NY)
SAME_DAY_AFTER = datetime(2026, 12, 3, 17, 0, tzinfo=NY)


class StaleTests(Base):
    def test_filled_records_price_and_backup(self):
        k = self.add("old", "20261127", "A", 4, "ACKED", "111")
        io = FakeIO([row("111", 4, 4, dt="20261127", px="83.16")])
        res = sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k)["state"], "FILLED")
        self.assertEqual(self.get(k)["filled_qty"], 4)
        self.assertEqual(str(self.get(k)["fill_price"]), "83.16")
        self.assertTrue(res["backup"] and Path(res["backup"]).is_file())
        self.assertEqual(len(res["actions"]), 1)

    def test_unfilled_cancelled_and_partial_keeps_filled(self):
        k1 = self.add("a", "20261127", "A", 3, "ACKED", "1")
        k2 = self.add("b", "20261127", "A", 5, "PARTIAL", "2")
        io = FakeIO([row("1", 3, 0, dt="20261127"), row("2", 5, 2, dt="20261127", px="10.5")])
        sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k1)["state"], "CANCELLED")
        self.assertEqual(self.get(k2)["state"], "CANCELLED")
        self.assertEqual(self.get(k2)["filled_qty"], 2)
        self.assertEqual(str(self.get(k2)["fill_price"]), "10.5")

    def test_missing_or_qty_mismatch_untouched_with_warning(self):
        k1 = self.add("a", "20261127", "A", 3, "ACKED", "1")
        k2 = self.add("b", "20261127", "A", 5, "ACKED", "2")
        io = FakeIO([row("2", 4, 4, dt="20261127")])               # 1번 없음, 2번 수량 불일치
        res = sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k1)["state"], "ACKED")
        self.assertEqual(self.get(k2)["state"], "ACKED")
        self.assertEqual(len(res["warnings"]), 2)
        self.assertEqual(res["actions"], [])

    def test_korean_date_found_by_number(self):
        k = self.add("a", "20261203", "A", 1, "ACKED", "77")
        io = FakeIO([row("77", 1, 1, dt="20261204")])              # 키움 주문일이 한국 날짜
        sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k)["state"], "FILLED")

    def test_same_day_before_close_not_touched_and_no_broker_call(self):
        k = self.add("a", "20261203", "B", 1, "ACKED", "5")
        io = FakeIO([row("5", 1, 1)])
        res = sweep.run_sweep(self.db, io, SAME_DAY_OPEN)
        self.assertEqual(self.get(k)["state"], "ACKED")
        self.assertEqual(io.calls, [])
        self.assertEqual(res["actions"], [])

    def test_same_day_after_close_cleaned(self):
        k = self.add("a", "20261203", "B", 1, "ACKED", "5")
        sweep.run_sweep(self.db, FakeIO([row("5", 1, 0)]), SAME_DAY_AFTER)
        self.assertEqual(self.get(k)["state"], "CANCELLED")

    def test_history_failure_warns_and_leaves_alone(self):
        k = self.add("a", "20261127", "A", 3, "ACKED", "1")
        res = sweep.run_sweep(self.db, FakeIO(fail=True), AFTER)
        self.assertEqual(self.get(k)["state"], "ACKED")
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIsNone(res["backup"])

    def test_preview_changes_nothing(self):
        k = self.add("a", "20261127", "A", 3, "ACKED", "1")
        res = sweep.run_sweep(self.db, FakeIO([row("1", 3, 3, dt="20261127")]), AFTER, apply=False)
        self.assertEqual(self.get(k)["state"], "ACKED")
        self.assertTrue(res["actions"][0]["text"].startswith("(보기만)"))
        self.assertIsNone(res["backup"])

    def test_nothing_to_do_no_broker_call(self):
        self.add("a", "20261203", "A", 1, "FILLED", "9")
        io = FakeIO()
        sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(io.calls, [])


class UnknownTests(Base):
    def test_one_candidate_links_even_before_close(self):
        k = self.add("ant", "20261203", "A", 1, "UNKNOWN")
        io = FakeIO([row("900", 1, 0, dt="20261203")])
        sweep.run_sweep(self.db, io, SAME_DAY_OPEN)
        self.assertEqual(self.get(k)["state"], "ACKED")
        self.assertEqual(self.get(k)["broker_order_no"], "900")

    def test_zero_candidates_rejected_only_after_close_margin(self):
        k = self.add("ant", "20261203", "A", 1, "UNKNOWN")
        io = FakeIO([row("1", 2, 0, dt="20261203"), row("2", 1, 0, dt="20261203", side="매도")])
        sweep.run_sweep(self.db, io, SAME_DAY_OPEN)
        self.assertEqual(self.get(k)["state"], "UNKNOWN")
        sweep.run_sweep(self.db, io, datetime(2026, 12, 3, 16, 35, tzinfo=NY))
        self.assertEqual(self.get(k)["state"], "UNKNOWN")           # 16:40 전
        sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k)["state"], "REJECTED")

    def test_known_order_not_reused(self):
        self.add("other", "20261203", "B", 1, "ACKED", "900", sym="ANT")
        k = self.add("ant", "20261203", "A", 1, "UNKNOWN")
        io = FakeIO([row("900", 1, 0, dt="20261203")])
        sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k)["state"], "REJECTED")           # 900 은 이미 다른 주문

    def test_two_candidates_warn_only(self):
        k = self.add("ant", "20261203", "A", 1, "UNKNOWN")
        io = FakeIO([row("1", 1, 0), row("2", 1, 0)])
        res = sweep.run_sweep(self.db, io, AFTER)
        self.assertEqual(self.get(k)["state"], "UNKNOWN")
        self.assertEqual(len(res["warnings"]), 1)

    def test_two_unknowns_same_candidate_warn_only(self):
        k1 = self.add("s1", "20261203", "A", 1, "UNKNOWN")
        k2 = self.add("s2", "20261203", "A", 1, "UNKNOWN")
        res = sweep.run_sweep(self.db, FakeIO([row("1", 1, 0)]), AFTER)
        self.assertEqual(self.get(k1)["state"], "UNKNOWN")
        self.assertEqual(self.get(k2)["state"], "UNKNOWN")
        self.assertEqual(len(res["warnings"]), 2)


class LogTests(Base):
    def test_warning_dedupe_and_summary(self):
        self.add("a", "20261127", "A", 3, "ACKED", "1")
        io = FakeIO([])
        res, fresh = sweep.run_and_log(self.db, io, AFTER)
        self.assertEqual(len(fresh), 1)
        res2, fresh2 = sweep.run_and_log(self.db, io, AFTER)
        self.assertEqual(len(res2["warnings"]), 1)
        self.assertEqual(fresh2, [])                                  # 12시간 안에는 다시 알리지 않음
        self.assertIn("경고 1건", sweep.summary_line(self.db, AFTER))

    def test_summary_when_nothing(self):
        self.assertIn("정리할 것 없음", sweep.summary_line(self.db, AFTER))


if __name__ == "__main__":
    unittest.main()
