"""sso_pro / sds_pro: tqqq_pro 와 같은 규칙, 신호 종목만 SSO (공통 규칙은 test_tqqq_pro 에서 검증)."""
import json
from pathlib import Path

from qt.strategies import load_strategy
from qt.tests.test_tqqq_pro import PIO, ProTests as _P

import qt.tests.test_tqqq_pro as base

TPL = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]


class SsoProTests(_P):
    """ProTests 를 SSO/SDS 전략 이름으로 다시 실행."""
    def go(self, sid, io, now, **kw):
        kw.setdefault("tp_multiplier", "1.12"); kw.setdefault("a_qty", 2); kw.setdefault("a_budget_krw", None)                 # 공통 규칙 테스트는 12% 기준 값으로 재사용 (10% 는 아래 전용 테스트)
        return super().go({"tqqq_pro": "sso_pro", "sqqq_pro": "sds_pro"}.get(sid, sid), io, now, **kw)

    def test_templates_disabled_and_signal_symbol(self):
        for sid, sym in (("sso_pro", "SSO"), ("sds_pro", "SDS")):
            t = TPL[sid]
            self.assertEqual((t["enabled"], t["sell_enabled"], t["symbol"]), (False, False, sym))
            st = load_strategy(sid, t)
            self.assertEqual((st.signal_symbol, st.signal_exchange, st.ema_fast, st.ema_slow), ("SSO", "NYSE", 10, 20))

    def test_take_profit_default_is_10pct(self):
        for sid in ("sso_pro", "sds_pro"):
            self.assertEqual(TPL[sid]["params"]["tp_multiplier"], "1.10")
            self.assertEqual(load_strategy(sid, {**TPL[sid], "params": {}}).params["tp_multiplier"], "1.10")
        s = {**TPL["sso_pro"], "enabled": True, "sell_enabled": True, "initial_position": {"shares": 3, "avg_cost": "50"}}
        from qt.core.engine import run_strategy
        from qt.tests.test_core import G, FakeSession, FakeTransport, at
        io = PIO(bull=True, qty=3, avg="50", ask="55.02")             # bid 55.00 = 50 x 1.10
        rep = run_strategy(load_strategy("sso_pro", s), s, G, self.db, FakeSession(2), io, at(11, 0), live=False, transport=FakeTransport())
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}, {"S": "55.00"})
        io = PIO(bull=True, qty=3, avg="50", ask="54.90")             # 10% 미만: 익절 없음
        rep = run_strategy(load_strategy("sso_pro", s), s, G, self.db, FakeSession(2), io, at(11, 0), live=False, transport=FakeTransport())
        self.assertEqual(rep["orders"], [])

    # ---- 매수 예산(원) 기반 수량 ----
    def _run(self, sid, ask, bull=True, live=False, budget=None, fx=None):
        from qt.core.engine import run_strategy
        from qt.tests.test_core import G, FakeSession, FakeTransport, at, ARM
        s = {**TPL[sid], "enabled": True, "sell_enabled": True, "initial_position": {"shares": 0, "avg_cost": "0"}}
        s["params"] = dict(s["params"])
        if budget is not None: s["params"]["a_budget_krw"] = budget
        if fx is not None: s["params"]["fx_krw_per_usd"] = fx
        tr = FakeTransport()
        rep = run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), PIO(bull=bull, qty=0, ask=ask, last=ask, cash="9999"),
                           at(15, 35), live=live, transport=tr, arm_token=ARM if live else None)
        return rep, tr, s

    def test_template_uses_200k_won_budget_not_fixed_qty(self):
        for sid in ("sso_pro", "sds_pro"):
            p = TPL[sid]["params"]
            self.assertEqual((p["a_budget_krw"], p["fx_krw_per_usd"], "a_qty" in p), ("200000", "1400", False))

    def test_budget_buys_max_shares_within_200k(self):
        for ask, want in (("50.00", 2), ("30.00", 4), ("100.00", 1), ("142.85", 1), ("20.00", 7)):
            rep, _, _ = self._run("sso_pro", ask)
            a = {o["slot"]: o for o in rep["orders"]}["A"]
            self.assertEqual(a["qty"], want, ask)
            self.assertLessEqual(a["qty"] * float(ask) * 1400, 200000)              # 예산 초과 없음
            self.assertGreater((a["qty"] + 1) * float(ask) * 1400, 200000)          # 한 주 더는 못 삼 (최대 수량)

    def test_qid_also_budget_based_on_bear_signal(self):
        rep, _, _ = self._run("sds_pro", "30.00", bull=False)
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 4})
        rep, _, _ = self._run("sds_pro", "30.00", bull=True)
        self.assertEqual(rep["orders"], [])

    def test_budget_below_one_share_skips_and_reports(self):
        from qt.core import journal
        from qt.report import skip_lines
        rep, tr, _ = self._run("sso_pro", "150.00", live=True)                       # 1주 210,000원 > 200,000원
        a = {o["slot"]: o for o in rep["orders"]}["A"]
        self.assertEqual(a["status"], "SKIPPED_BUDGET_BELOW_ONE_SHARE")
        self.assertEqual(tr.calls, [])                                                # 주문 없음
        sk = journal.recent_skips(self.db, "sso_pro", "20261101")
        self.assertEqual([(k["reason"], k["slot"]) for k in sk], [("SKIPPED_BUDGET_BELOW_ONE_SHARE", "A")])
        txt = "\n".join(skip_lines(sk, []))
        self.assertIn("1주도 살 수 없어", txt)
        self.assertIn("₩210,000", txt)
        self.assertIn("₩200,000", txt)
        self.assertNotIn("0주", txt)

    def test_custom_budget_and_fx(self):
        rep, _, _ = self._run("sso_pro", "50.00", budget="400000", fx="1500")        # 1주 75,000원 -> 5주
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"]}, {"A": 5})

    def test_default_signal_symbol_is_qld_even_without_params(self):
        t = {**TPL["sds_pro"], "params": {}}
        self.assertEqual(load_strategy("sds_pro", t).signal_symbol, "SSO")


del _P
