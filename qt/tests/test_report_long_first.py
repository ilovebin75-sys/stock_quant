"""아침리포트: 롱 우선 시작 진행/종료(처음 EMA 강세) 안내 줄."""
import unittest
from datetime import date, timedelta
from decimal import Decimal

from qt.report import long_first_text
from qt.core.indicators import compute_ema_signal


class S:
    def __init__(self, lf=date(2026, 11, 23), long_side=True):
        self.long_first_from, self.long_side = lf, long_side
        self.ema_fast, self.ema_slow = 3, 25


class IO:
    def __init__(self, t):
        self.t = t

    def trend(self, st):
        if isinstance(self.t, Exception):
            raise self.t
        return self.t


def tr(seen, first=None, f="49.0", s="50.0"):
    return {"ema_fast": Decimal(f), "ema_slow": Decimal(s), "bull_seen_since": seen, "first_bull_date": first}


class ReportLongFirstTests(unittest.TestCase):
    def test_not_applicable(self):
        self.assertIsNone(long_first_text(S(lf=None), IO(tr(False))))
        self.assertIsNone(long_first_text(S(long_side=False), IO(tr(False))))
        self.assertIsNone(long_first_text(S(), None))
        self.assertIsNone(long_first_text(S(), IO(RuntimeError("x"))))

    def test_in_progress(self):
        t = long_first_text(S(), IO(tr(False)))
        self.assertIn("진행 중", t)
        self.assertIn("2026-11-23", t)
        self.assertIn("-2.0%", t)

    def test_first_bull_fresh_and_old(self):
        t = long_first_text(S(), IO(tr(True, "2026-12-02", "51", "50")), today=date(2026, 12, 3))
        self.assertIn("🔔 새로 종료", t)
        self.assertIn("2026-12-02", t)
        t2 = long_first_text(S(), IO(tr(True, "2026-12-02", "51", "50")), today=date(2026, 12, 20))
        self.assertNotIn("🔔", t2)
        self.assertIn("종료", t2)

    def test_no_data(self):
        self.assertIn("가져오지 못했습니다", long_first_text(S(), IO(None)))

    def test_indicator_first_bull_date(self):
        today = date(2026, 11, 23)
        down = [Decimal(200 - i) for i in range(80)] + [Decimal(120 + 10 * i) for i in range(10)]
        n = len(down)
        rows = [{"dt": (today - timedelta(days=n - i)).strftime("%Y%m%d"), "cur_prc": str(c)} for i, c in enumerate(down)]
        r = compute_ema_signal(rows, today, Decimal("300"), 3, 25, bull_since=today - timedelta(days=9))
        self.assertTrue(r["bull_seen_since"])
        self.assertIsNotNone(r["first_bull_date"])
        r0 = compute_ema_signal(rows, today, Decimal("300"), 3, 25, bull_since=today)
        self.assertTrue(r0["bull_seen_since"] is True and r0["first_bull_date"] == today.isoformat())
