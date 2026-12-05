import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from qt import intraday_watch as w

KST = ZoneInfo("Asia/Seoul")


def mk(n, drop_last=False, vol_last=100):
    rows, c = [], 100.0
    for i in range(n):
        c *= 1 + (0.0003 if i % 2 else -0.0003)
        rows.append((1000000 + i * 60, c, 100, c, c))
    if drop_last:
        base = rows[-16][1]
        for j in range(15):
            i = len(rows) - 15 + j
            c = base * (1 - 0.01 * (j + 1) / 15)
            rows[i] = (rows[i][0], c, vol_last, c, c)
    return rows


class T(unittest.TestCase):
    def test_parse(self):
        o = {"chart": {"result": [{"timestamp": [1, 2, 3], "indicators": {"quote": [
            {"close": [1.0, None, 3.0], "volume": [5, None, 7], "high": [1, None, 3], "low": [1, None, 3]}]}}]}}
        self.assertEqual([r[0] for r in w.parse_yahoo(o)], [1, 3])
        self.assertEqual(w.parse_yahoo({}), [])

    def test_merge_dedupe(self):
        m = w.merge([(1, 1.0, 1, 1, 1), (2, 2.0, 1, 1, 1)], [(2, 9.0, 1, 1, 1), (3, 3.0, 1, 1, 1)])
        self.assertEqual([r[0] for r in m], [1, 2, 3])
        self.assertEqual(m[1][1], 9.0)

    def test_krx_open(self):
        self.assertTrue(w.krx_open(datetime(2026, 12, 7, 10, 0, tzinfo=KST)))
        self.assertFalse(w.krx_open(datetime(2026, 12, 7, 16, 0, tzinfo=KST)))
        self.assertFalse(w.krx_open(datetime(2026, 12, 5, 10, 0, tzinfo=KST)))

    def test_short_data(self):
        self.assertFalse(w.evaluate(mk(50))["triggered"])

    def test_no_signal_calm(self):
        self.assertFalse(w.evaluate(mk(1000))["triggered"])

    def test_signal_drop_volume(self):
        ev = w.evaluate(mk(1000, True, 1000))
        self.assertTrue(ev["triggered"], ev)

    def test_drop_without_volume(self):
        ev = w.evaluate(mk(1000, True, 100))
        self.assertFalse(ev["triggered"])

    def test_alert_text(self):
        ev = w.evaluate(mk(1000, True, 1000))
        self.assertIn("주문 없음", w.format_alert(ev, 2500.0))

    def test_paper_stop_and_close(self):
        def inv(prices):
            return [(1800000000 + i * 60, p, 1, p, p) for i, p in enumerate(prices)]
        base = datetime.fromtimestamp(1800000000, KST)
        # 시작시각이 정규장 안이 되도록 보정
        import qt.intraday_watch as m
        day0 = int(datetime(2026, 12, 7, 10, 0, tzinfo=KST).timestamp())
        rows = [(day0 + i * 60, p, 1, p, p) for i, p in enumerate([100, 101, 102, 103, 104, 105, 106, 99, 98])]
        r = m.simulate_paper(rows, day0, 100.0)          # 5분 뒤(i=5)부터 평단 100 이하 -> i=7 에서 99
        self.assertEqual(r[0], "STOP")
        rows2 = [(day0 + i * 60, p, 1, p, p) for i, p in enumerate([100, 99, 101, 102, 103, 104, 105])]
        r2 = m.simulate_paper(rows2, day0, 100.0)        # 5분 안의 하락은 무시 -> 종가 매도
        self.assertEqual(r2[0], "CLOSE")

    def test_entry_filter(self):
        import qt.intraday_watch as m
        d1 = int(datetime(2026, 12, 4, 15, 0, tzinfo=KST).timestamp())
        d2 = int(datetime(2026, 12, 7, 10, 0, tzinfo=KST).timestamp())
        ks = [(d1, 100.0, 1, 1, 1), (d2, 101.0, 1, 1, 1)]
        iv = [(d1, 100.0, 1, 1, 1), (d2, 98.0, 1, 1, 1)]
        ok, kc, ic = m.entry_filter(ks, iv, datetime(2026, 12, 7).date())
        self.assertTrue(ok)
        ok2, _, _ = m.entry_filter(ks, ks, datetime(2026, 12, 7).date())
        self.assertFalse(ok2)

    def test_t0_and_slope(self):
        import qt.intraday_watch as m
        d = datetime(2026, 12, 7).date()
        t9 = int(datetime(2026, 12, 7, 9, 0, tzinfo=KST).timestamp())
        n = 120
        inv = [(t9 + i * 60, 100.0 if i < 2 else (97.0 if i < 60 else 100.0 + (i - 60) * 0.1), 1, 1, 1) for i in range(n)]
        t0s = m.find_t0s(inv, d)
        self.assertEqual(t0s, [t9 + 60 * 60])
        nq = [(t9 + i * 60, 100.0 - max(0, i - 60) * 0.1, 1, 1, 1) for i in range(n)]
        ks = [(t9 + i * 60, 100.0 - max(0, i - 60) * 0.2, 1, 1, 1) for i in range(n)]
        sg = m.slope_signal(t0s[0], nq, ks, inv)
        self.assertTrue(sg["buy"], sg)
        ks2 = [(t9 + i * 60, 100.0 - max(0, i - 60) * 0.01, 1, 1, 1) for i in range(n)]
        self.assertFalse(m.slope_signal(t0s[0], nq, ks2, inv)["buy"])

    def test_prune(self):
        import time
        now = int(time.time())
        rows = [(now - 100 * 86400, 1.0, 1, 1, 1), (now - 10 * 86400, 2.0, 1, 1, 1)]
        self.assertEqual(len(w.prune(rows)), 1)


if __name__ == "__main__":
    unittest.main()
