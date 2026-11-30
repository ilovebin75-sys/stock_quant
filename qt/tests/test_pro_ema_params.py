"""롱숏전략별 EMA(빠름/느림) 값이 전략에 그대로 쓰이는지 (3/25, 8/12, 3/20 등)."""
import unittest

from qt.strategies import load_strategy
from qt.tests.test_tqqq_pro import TPL, cfg

PRO = sorted(k for k in TPL if k.endswith("_pro"))


class EmaParamTests(unittest.TestCase):
    def test_custom_ema_values_are_used(self):
        for fast, slow in ((3, 25), (8, 12), (3, 20), (7, 20), (5, 25)):
            for sid in PRO:
                s = cfg(sid, 0, "0", ema_fast=fast, ema_slow=slow)
                st = load_strategy(sid, s)
                self.assertEqual((st.ema_fast, st.ema_slow), (fast, slow), sid)

    def test_fast_not_below_slow_is_rejected(self):
        for sid in PRO:
            with self.assertRaises(Exception):
                load_strategy(sid, cfg(sid, 0, "0", ema_fast=25, ema_slow=25))


if __name__ == "__main__":
    unittest.main()
