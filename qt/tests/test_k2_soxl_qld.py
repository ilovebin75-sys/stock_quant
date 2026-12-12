"""k2 soxl_qld: bin soxl_qld 와 같은 손절(L)·1회차 MACD 진입 규칙. bin 테스트(test_soxl_stop / test_soxl_qld)를 module 만 'k2.soxl_qld' 로 바꿔 그대로 돌린다."""
import inspect
import unittest
from unittest import mock

from qt.strategies import load_strategy as _real_load
from qt.tests import test_soxl_qld as _A
from qt.tests import test_soxl_stop as _B


def _k2_load(name, cfg, *a, **k):
    if name == "soxl_qld":
        cfg = {**cfg, "module": "k2.soxl_qld"}                      # 전략 id(soxl_qld)는 그대로, 모듈만 k2 판
    return _real_load(name, cfg, *a, **k)


def _wrap(mod, cls):
    class K2(cls):
        __doc__ = f"k2 판: {cls.__doc__}"

        def setUp(self):
            p = mock.patch.object(mod, "load_strategy", _k2_load)
            p.start()
            self.addCleanup(p.stop)
            super().setUp()
    K2.__name__ = "K2_" + cls.__name__
    K2.__qualname__ = K2.__name__
    return K2


for _mod in (_A, _B):
    for _n, _c in list(vars(_mod).items()):
        if inspect.isclass(_c) and issubclass(_c, unittest.TestCase) and _c.__module__ == _mod.__name__ \
                and _c.__name__ not in ("Base",) and any(m.startswith("test") for m in dir(_c)):
            globals()["K2_" + _n] = _wrap(_mod, _c)


class K2SoxlLabel(unittest.TestCase):
    def test_label_and_symbol(self):
        st = _k2_load("soxl_qld", {**_B.cfg(order_budget_krw="300000"), "symbol": "SOXL"})
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("SOXL_QLD", "SOXL", 20))
        self.assertTrue(st._stop_on() and st._gate_on())
        self.assertIn("k2.strategies.soxl_qld", type(st).__module__)       # bin 이 아니라 k2 판을 쓰는지

    def test_first_entry_rsi_gate_default_off(self):
        st = _k2_load("soxl_qld", {**_B.cfg(order_budget_krw="300000"), "symbol": "SOXL"})
        class C: ever_bought = False
        self.assertFalse(st._needs_rsi(C()))


if __name__ == "__main__":
    unittest.main()
