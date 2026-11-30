"""soxl_pro / soxs_pro: tqqq_pro 와 같은 규칙, 신호 종목만 SOXL (공통 규칙은 test_tqqq_pro 에서 검증)."""
import json
from pathlib import Path

from qt.strategies import load_strategy
from qt.tests.test_tqqq_pro import PIO, ProTests as _P

import qt.tests.test_tqqq_pro as base

TPL = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]


class SoxlProTests(_P):
    """ProTests 를 SOXL/SOXS 전략 이름으로 다시 실행."""
    def go(self, sid, io, now, **kw):
        kw.setdefault("tp_multiplier", "1.12"); kw.setdefault("a_qty", 2); kw.setdefault("a_budget_krw", None)   # 공통 규칙 테스트는 2주 기준 (템플릿 기본은 4주, 아래 전용 테스트)                 # 공통 규칙 테스트는 12% 기준 값으로 재사용 (12% 는 아래 전용 테스트)
        return super().go({"tqqq_pro": "soxl_pro", "sqqq_pro": "soxs_pro"}.get(sid, sid), io, now, **kw)

    def test_templates_disabled_and_signal_symbol(self):
        for sid, sym in (("soxl_pro", "SOXL"), ("soxs_pro", "SOXS")):
            t = TPL[sid]
            self.assertEqual((t["enabled"], t["sell_enabled"], t["symbol"]), (False, False, sym))
            st = load_strategy(sid, t)
            self.assertEqual((st.signal_symbol, st.signal_exchange, st.ema_fast, st.ema_slow), ("SOXL", "AMEX", 10, 20))

    def test_take_profit_default_is_12pct(self):
        for sid in ("soxl_pro", "soxs_pro"):
            self.assertEqual(TPL[sid]["params"]["tp_multiplier"], "1.12")
        s = {**TPL["soxl_pro"], "enabled": True, "sell_enabled": True, "initial_position": {"shares": 3, "avg_cost": "50"}}
        from qt.core.engine import run_strategy
        from qt.tests.test_core import G, FakeSession, FakeTransport, at
        io = PIO(bull=True, qty=3, avg="50", ask="56.02")             # bid 56.00 = 50 x 1.12
        rep = run_strategy(load_strategy("soxl_pro", s), s, G, self.db, FakeSession(2), io, at(11, 0), live=False, transport=FakeTransport())
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}, {"S": "56.00"})
        io = PIO(bull=True, qty=3, avg="50", ask="55.90")             # 12% 미만: 익절 없음
        rep = run_strategy(load_strategy("soxl_pro", s), s, G, self.db, FakeSession(2), io, at(11, 0), live=False, transport=FakeTransport())
        self.assertEqual(rep["orders"], [])

    def test_default_signal_symbol_is_qld_even_without_params(self):
        t = {**TPL["soxs_pro"], "params": {}}
        self.assertEqual(load_strategy("soxs_pro", t).signal_symbol, "SOXL")


del _P
