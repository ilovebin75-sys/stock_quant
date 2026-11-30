"""전환 전략 6개(tqqq/sqqq/soxl/soxs/spxl/spxs _pro) 의 매수 수량 = 예산(원) 안 최대 주수 (공통 로직은 test_qld_pro 에서도 검증)."""
import json
from pathlib import Path

from qt.core import journal
from qt.core.engine import run_strategy
from qt.report import skip_lines
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeSession, FakeTransport, at
from qt.tests.test_tqqq_pro import PIO

TPL = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]
PAIRS = {"tqqq_pro": True, "sqqq_pro": False, "soxl_pro": True, "soxs_pro": False, "spxl_pro": True, "spxs_pro": False}   # id -> 롱 쪽 여부


class ProBudgetTests(Base):
    def run_(self, sid, ask, bull=None, live=False, **over):
        bull = PAIRS[sid] if bull is None else bull                   # 기본: 이 전략이 사는 방향의 신호
        s = {**TPL[sid], "enabled": True, "sell_enabled": True, "initial_position": {"shares": 0, "avg_cost": "0"}}
        s["params"] = {**s["params"], **over}
        tr = FakeTransport()
        rep = run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), PIO(bull=bull, qty=0, ask=ask, last=ask, cash="9999"),
                           at(15, 35), live=live, transport=tr, arm_token=ARM if live else None)
        return rep, tr

    def test_templates_use_budget_not_fixed_qty(self):
        for sid in PAIRS:
            p = TPL[sid]["params"]
            self.assertEqual((p["a_budget_krw"], p["fx_krw_per_usd"], "a_qty" in p), ("200000", "1400", False), sid)

    def test_max_shares_within_200k_for_every_pair(self):
        for sid in PAIRS:
            for ask, want in (("50.00", 2), ("30.00", 4), ("100.00", 1), ("20.00", 7)):
                rep, _ = self.run_(sid, ask)
                a = {o["slot"]: o for o in rep["orders"]}["A"]
                self.assertEqual(a["qty"], want, (sid, ask))
                self.assertLessEqual(a["qty"] * float(ask) * 1400, 200000)
                self.assertGreater((a["qty"] + 1) * float(ask) * 1400, 200000)

    def test_below_one_share_is_skipped_and_reported(self):
        for sid in PAIRS:
            self.setUp()                                               # 전략마다 새 저널
            rep, tr = self.run_(sid, "150.00", live=True)             # 1주 210,000원 > 200,000원
            a = {o["slot"]: o for o in rep["orders"]}["A"]
            self.assertEqual((a["status"], tr.calls), ("SKIPPED_BUDGET_BELOW_ONE_SHARE", []), sid)
            sk = journal.recent_skips(self.db, sid, "20261101")
            self.assertEqual([k["reason"] for k in sk], ["SKIPPED_BUDGET_BELOW_ONE_SHARE"], sid)
            txt = "\n".join(skip_lines(sk, []))
            self.assertIn("1주도 살 수 없어", txt)
            self.assertIn("₩210,000", txt)

    def test_opposite_signal_does_not_buy(self):
        for sid, long_side in PAIRS.items():
            rep, _ = self.run_(sid, "30.00", bull=not long_side)
            self.assertEqual([o for o in rep["orders"] if o["slot"] == "A"], [], sid)
