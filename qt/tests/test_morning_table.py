import unittest
from datetime import date
from qt import morning_table as m


class T(unittest.TestCase):
    def test_fill_kind(self):
        self.assertEqual(m.fill_kind(3, 0, "ACKED", {"ord_qty": "3", "cntr_qty": "3"}), "filled")
        self.assertEqual(m.fill_kind(3, 0, "ACKED", {"ord_qty": "3", "cntr_qty": "1"}), "partial")
        self.assertEqual(m.fill_kind(3, 0, "CANCELLED", {"ord_qty": "3", "cntr_qty": "0"}), "open")
        self.assertEqual(m.fill_kind(3, 3, "FILLED", None), "filled")
        self.assertEqual(m.fill_kind(3, 0, "REJECTED", None), "unsent")

    def test_tally_and_render(self):
        items = [
            dict(day="20261201", side="BUY", state="FILLED", qty=1, kind="filled", desc="A 매수 1주"),
            dict(day="20261201", side="BUY", state="CANCELLED", qty=3, kind="open", desc="B 매수 3주 LIMIT @ 46.93"),
            dict(day="20261130", side="SELL", state="ACKED", qty=28, kind="open", desc="S 매도 28주 LIMIT @ 191.54"),
            dict(day="20261201", side="SELL", state="REJECTED", qty=1, kind="unsent", desc="x"),
        ]
        t = m.tally(items, "20261201")
        self.assertEqual((t["bf"], t["bo"], t["sf"], t["so"], t["carry_s"], t["unsent"]), (1, 1, 0, 0, 1, 1))
        txt = m.render_table("20261201", [("tqqq_qld", t, 1)])
        self.assertIn("tqqq_qld", txt)
        self.assertIn("합계", txt)
        self.assertIn("건너뜀 1", txt)
        self.assertIn("이월 매수0/매도1", txt)
        self.assertIn("B 매수 3주", txt)

    def test_nq30_items_dedupe_and_skip(self):
        rows = [
            {"key": "2026-11-30:MU:B2", "ticker": "MU", "side": "BUY", "qty": 4, "price": 733.92, "state": "RESERVED", "ny_day": "2026-11-30"},
            {"key": "2026-11-30:MU:B2", "ticker": "MU", "side": "BUY", "qty": 4, "price": 733.92, "state": "ACKED", "ord_no": "71564", "ny_day": "2026-11-30", "order_type": "loc"},
        ]
        its = m.nq30_items(rows, {"71564": {"ord_qty": "4", "cntr_qty": "4"}})
        self.assertEqual(len(its), 1)
        self.assertEqual(its[0]["kind"], "filled")
        self.assertEqual(its[0]["day"], "20261130")

    def test_ref_day(self):
        from datetime import datetime
        from qt.core.common import NY
        class S:
            def last_session_on_or_before(self, d): return d
        self.assertEqual(m.ref_trading_day(datetime(2026, 12, 2, 7, 0, tzinfo=NY), S()), date(2026, 12, 1))
        self.assertEqual(m.ref_trading_day(datetime(2026, 12, 2, 16, 30, tzinfo=NY), S()), date(2026, 12, 2))


if __name__ == "__main__":
    unittest.main()


class SkipReasonTests(unittest.TestCase):
    def test_skip_reason_cash(self):
        from qt import morning_table as m
        t = m.tally([], "20261202")
        self.assertIn("건너뜀 2(현금부족 2)", m.note_text(t, {"SKIPPED_INSUFFICIENT_ORDERABLE_CASH": 2}))
        self.assertIn("건너뜀 1", m.note_text(t, 1))

    def test_skip_reason_mixed(self):
        from qt import morning_table as m
        t = m.tally([], "20261202")
        txt = m.note_text(t, {"SKIPPED_INSUFFICIENT_ORDERABLE_CASH": 1, "SKIPPED_OVER_NOTIONAL_CAP": 1})
        self.assertIn("건너뜀 2(", txt)
        self.assertIn("현금부족 1", txt)


class OrdersRetryTests(unittest.TestCase):
    """아침 요약표 주문내역 조회 재시도 (읽기 전용) [2026-12-06]"""

    class IO:
        def __init__(self, errs):
            self.errs, self.calls = list(errs), 0

        def orders(self, st):
            self.calls += 1
            if self.errs:
                raise self.errs.pop(0)
            return ["ok"]

    def test_retry_on_429_then_ok(self):
        io = self.IO([RuntimeError("HTTP 요청 실패 (429): 허용된 요청 개수를 초과"), RuntimeError("429")])
        waits = []
        self.assertEqual(m._orders_retry(io, None, sleep=waits.append), ["ok"])
        self.assertEqual((io.calls, waits), (3, [0.5, 1.5]))

    def test_retry_on_timeout(self):
        io = self.IO([RuntimeError("Read timed out. (read timeout=30)")])
        self.assertEqual(m._orders_retry(io, None, sleep=lambda s: None), ["ok"])

    def test_gives_up_after_3_retries(self):
        io = self.IO([RuntimeError("429")] * 9)
        with self.assertRaises(RuntimeError):
            m._orders_retry(io, None, sleep=lambda s: None)
        self.assertEqual(io.calls, 4)

    def test_other_errors_not_retried(self):
        io = self.IO([ValueError("bad")])
        with self.assertRaises(ValueError):
            m._orders_retry(io, None, sleep=lambda s: None)
        self.assertEqual(io.calls, 1)
