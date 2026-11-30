"""쌍(_pro) 전략: 증권앱에서 직접 판 수량이 장부에 자동 반영되는지 (전체 매도 / 일부 매도 / 근거 없음 / 열린 주문)."""
import unittest

from qt.core import journal
from qt.core.engine import run_strategy
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeSession, FakeTransport, at
from qt.tests.test_tqqq_pro import PIO, TPL, cfg

PRO = sorted(k for k in TPL if k.endswith("_pro"))


class ManualSellTests(Base):
    def go(self, sid, io, shares, avg="50", now=None, live=False, **kw):
        s = cfg(sid, shares, avg, **kw)
        rep = run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), io, now or at(11, 0), live=live,
                           transport=FakeTransport(), arm_token=ARM if live else None)
        return s, rep

    def sell_row(self, sid, qty, no="000077777"):
        sym = TPL[sid]["symbol"]
        return {"ord_dt": "20261130", "ord_no": no, "stk_cd": sym, "slby_tp_nm": "매도",
                "ord_qty": str(qty), "cntr_qty": str(qty), "ord_remnq": "0", "cntr_uv": "55.00"}

    def test_all_pro_have_auto_rebase_flag(self):
        for sid in PRO:
            self.assertIs(TPL[sid].get("auto_rebase_manual_sell"), True, sid)

    def test_full_manual_sell_is_rebased_to_zero(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"j{i}.sqlite3")
            _, rep = self.go(sid, PIO(bull=True, qty=0, rows=[self.sell_row(sid, 3)]), 3)
            self.assertEqual(rep["status"], "OK", (sid, rep))
            self.assertEqual(rep["preflight"]["shares"], 0, sid)
            self.assertIn("수동 매도 감지", rep["notes"][0], sid)

    def test_partial_manual_sell_is_rebased_to_broker_qty(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"p{i}.sqlite3")
            _, rep = self.go(sid, PIO(bull=True, qty=1, avg="50", rows=[self.sell_row(sid, 2)]), 3)
            self.assertEqual(rep["status"], "OK", (sid, rep))
            self.assertEqual(rep["preflight"]["shares"], 1, sid)

    def test_zero_without_sell_evidence_blocks(self):
        for i, sid in enumerate(PRO):
            self.db = self.db.with_name(f"z{i}.sqlite3")
            _, rep = self.go(sid, PIO(bull=True, qty=0, rows=[]), 3)
            self.assertEqual(rep["status"], "BLOCKED", sid)

    def test_manual_sell_then_signal_buy_still_goes_out(self):
        sid = "tqqq_pro"
        s = cfg(sid, 2, "50")
        tr = FakeTransport()
        rep = run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2),
                           PIO(bull=True, qty=0, rows=[self.sell_row(sid, 2)]), at(15, 35), live=True,
                           transport=tr, arm_token=ARM)
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual([c["slot"] for c in tr.calls], ["A"])


if __name__ == "__main__":
    unittest.main()
