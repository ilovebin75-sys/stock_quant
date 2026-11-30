"""롱숏전략(_pro): 증권앱에서 직접 산 수량이 장부에 자동 반영되는지 (근거 있음 / 근거 없음 / 열린 주문 / 플래그 없음)."""
import unittest

from qt.core.engine import run_strategy
from qt.strategies import load_strategy
from qt.tests.test_core import G, Base, FakeSession, at
from qt.tests.test_tqqq_pro import PIO, TPL, cfg

PRO = sorted(k for k in TPL if k.endswith("_pro"))


class ManualBuyTests(Base):
    def go(self, sid, io, shares=3, avg="50", flag=True):
        s = {**cfg(sid, shares, avg), "auto_rebase_manual_buy": flag}
        return run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), io, at(11, 0))

    def buy_row(self, sid, qty, no="000088888"):
        return {"ord_dt": "20261130", "ord_no": no, "stk_cd": TPL[sid]["symbol"], "slby_tp_nm": "매수",
                "ord_qty": str(qty), "cntr_qty": str(qty), "ord_remnq": "0", "cntr_uv": "55.00"}

    def test_manual_buy_is_rebased_to_broker_qty_and_avg(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"b{i}.sqlite3")
            rep = self.go(sid, PIO(bull=True, qty=5, avg="52", rows=[self.buy_row(sid, 2)]))
            self.assertEqual(rep["status"], "OK", (sid, rep))
            self.assertEqual(rep["preflight"]["shares"], 5, sid)
            self.assertEqual(rep["preflight"]["avg_cost"], "52", sid)
            self.assertIn("수동 매수 감지", rep["notes"][0], sid)

    def test_without_buy_evidence_blocks(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"n{i}.sqlite3")
            rep = self.go(sid, PIO(bull=True, qty=5, avg="52", rows=[]))
            self.assertEqual(rep["status"], "BLOCKED", sid)

    def test_buy_smaller_than_difference_blocks(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"s{i}.sqlite3")
            rep = self.go(sid, PIO(bull=True, qty=6, avg="52", rows=[self.buy_row(sid, 2)]))
            self.assertEqual(rep["status"], "BLOCKED", sid)

    def test_flag_off_still_blocks(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"f{i}.sqlite3")
            rep = self.go(sid, PIO(bull=True, qty=5, avg="52", rows=[self.buy_row(sid, 2)]), flag=False)
            self.assertEqual(rep["status"], "BLOCKED", sid)


if __name__ == "__main__":
    unittest.main()
