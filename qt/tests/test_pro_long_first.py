"""롱숏전략 롱 우선 시작: 시작일 이후 EMA 강세가 한 번도 없었으면 신호를 강세로 보고 롱만 매수 (처음 강세 이후엔 원래 신호)."""
import unittest
from datetime import date, timedelta
from decimal import Decimal

from qt.core.common import Blocked
from qt.core.engine import run_strategy
from qt.core.indicators import compute_ema_signal
from qt.strategies import load_strategy
from qt.tests.test_core import G, Base, FakeSession, at
from qt.tests.test_tqqq_pro import PIO, TPL, cfg

PRO = sorted(k for k in TPL if k.endswith("_pro"))
LONGS = ("tqqq_pro", "qld_pro", "soxl_pro", "usd_pro")
INV = {"tqqq_pro": "sqqq_pro", "qld_pro": "qid_pro", "soxl_pro": "soxs_pro", "usd_pro": "ssg_pro"}


class FIO(PIO):
    """EMA 는 약세(10<=10) 이고 bull_seen_since 만 지정."""
    def __init__(self, seen, **kw):
        super().__init__(bull=False, **kw)
        self.seen = seen

    def trend(self, strategy):
        t = super().trend(strategy)
        if getattr(strategy, "long_first_from", None) is not None:
            t["bull_seen_since"] = self.seen
        return t


class IndicatorTests(unittest.TestCase):
    def rows(self, closes, today):
        n = len(closes)
        return [{"dt": (today - timedelta(days=n - i)).strftime("%Y%m%d"), "cur_prc": str(c)} for i, c in enumerate(closes)]

    def test_bull_seen_false_in_downtrend_true_after_rally(self):
        today = date(2026, 11, 23)
        down = [Decimal(200 - i) for i in range(90)]
        r = compute_ema_signal(self.rows(down, today), today, Decimal("100"), 3, 25, bull_since=today - timedelta(days=5))
        self.assertIs(r["bull_seen_since"], False)
        rally = down[:80] + [Decimal(120 + 10 * i) for i in range(10)]
        r2 = compute_ema_signal(self.rows(rally, today), today, Decimal("300"), 3, 25, bull_since=today - timedelta(days=5))
        self.assertIs(r2["bull_seen_since"], True)
        self.assertNotIn("bull_seen_since", compute_ema_signal(self.rows(down, today), today, Decimal("100"), 3, 25))


class LongFirstTests(Base):
    def go(self, sid, io, shares=0, avg="0", **params):
        s = cfg(sid, shares, avg, **params)
        return run_strategy(load_strategy(sid, s), s, G, self.db, FakeSession(2), io, at(15, 35))

    def test_forced_long_buys_long_and_sells_inverse(self):
        for i, lg in enumerate(LONGS):
            self.db = self.db.with_name(f"l{i}.sqlite3")
            rep = self.go(lg, FIO(False, qty=0), long_first=True, long_first_from="20261123")
            self.assertEqual([o["slot"] for o in rep["orders"]], ["A"], lg)
            self.db = self.db.with_name(f"i{i}.sqlite3")
            rep = self.go(INV[lg], FIO(False, qty=3, avg="50"), shares=3, avg="50", long_first=True, long_first_from="20261123")
            self.assertEqual([o["slot"] for o in rep["orders"]], ["X"], INV[lg])

    def test_after_first_bull_follows_real_signal(self):
        for i, lg in enumerate(LONGS):
            self.db = self.db.with_name(f"a{i}.sqlite3")
            rep = self.go(lg, FIO(True, qty=0), long_first=True, long_first_from="20261123")
            self.assertEqual(rep["orders"], [], lg)                       # 강세를 본 뒤 약세 -> 롱 매수 없음
            self.db = self.db.with_name(f"b{i}.sqlite3")
            rep = self.go(INV[lg], FIO(True, qty=0), long_first=True, long_first_from="20261123")
            self.assertEqual([o["slot"] for o in rep["orders"]], ["A"], INV[lg])

    def test_flag_off_is_unchanged(self):
        for i, lg in enumerate(LONGS):
            self.db = self.db.with_name(f"o{i}.sqlite3")
            self.assertEqual(self.go(lg, FIO(False, qty=0))["orders"], [], lg)

    def test_invalid_start_date_blocks(self):
        for bad in ("", "2026-11-23", "20261340", "abc"):
            with self.assertRaises(Blocked):
                load_strategy("tqqq_pro", cfg("tqqq_pro", 0, "0", long_first=True, long_first_from=bad))


if __name__ == "__main__":
    unittest.main()
