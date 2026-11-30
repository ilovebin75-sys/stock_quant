"""일목균형표(구름대) 일일 리포트 섹션 테스트."""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from qt import ichimoku_view as iv
from qt.core.common import NY


def make_rows(closes, start=date(2026, 1, 5)):
    rows, d = [], start
    for c in closes:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        rows.append({"dt": d.strftime("%Y%m%d"), "cur_prc": f"{c:.4f}", "high_pric": f"{c * 1.01:.4f}", "low_pric": f"{c * 0.99:.4f}"})
        d += timedelta(days=1)
    return list(reversed(rows))                       # 키움은 최신순


UP = [100 + i for i in range(100)]
MORNING = datetime(2026, 11, 30, 7, 0, tzinfo=NY)    # 충분히 뒤라 모든 봉이 완결


class IchimokuViewTests(unittest.TestCase):
    def test_rising_series_is_above_cloud(self):
        r = iv.analyze(make_rows(UP), MORNING)
        self.assertEqual(r["state"], "위")
        self.assertGreater(r["gap"], 0)
        self.assertIsNone(r["move"])

    def test_falling_series_is_below_cloud(self):
        r = iv.analyze(make_rows([300 - i for i in range(100)]), MORNING)
        self.assertEqual(r["state"], "아래")
        self.assertLess(r["gap"], 0)

    def test_drop_from_above_to_below_is_detected_with_days_ago(self):
        closes = UP + [150, 110, 82]                    # 구름 위에 있다가 3일 연속 급락
        r = iv.analyze(make_rows(closes), MORNING)
        self.assertEqual(r["state"], "아래")
        self.assertEqual(r["move"], "위→아래")
        self.assertLessEqual(r["ago"], 3)

    def test_jump_from_below_to_above_is_detected(self):
        closes = [300 - i for i in range(100)] + [250, 310, 380]
        r = iv.analyze(make_rows(closes), MORNING)
        self.assertEqual(r["state"], "위")
        self.assertEqual(r["move"], "아래→위")

    def test_not_enough_bars_returns_none(self):
        self.assertIsNone(iv.analyze(make_rows(UP[:60]), MORNING))
        self.assertIsNone(iv.analyze(None, MORNING))

    def test_in_progress_bar_is_excluded_before_close(self):
        rows = make_rows(UP)
        last = rows[0]["dt"]
        d = datetime.strptime(last, "%Y%m%d")
        before = datetime(d.year, d.month, d.day, 12, 0, tzinfo=NY)          # 장중: 오늘 봉 제외
        after = datetime(d.year, d.month, d.day, 17, 0, tzinfo=NY)           # 마감 후: 포함
        self.assertEqual(len(iv.parse_bars(rows, before)), len(rows) - 1)
        self.assertEqual(len(iv.parse_bars(rows, after)), len(rows))

    def test_forward_split_is_adjusted(self):
        closes = UP[:60] + [c / 3 for c in UP[60:]]                         # 60번째 봉에서 3:1 분할(원본 일봉은 그대로)
        bars, fixed = iv.adjust_splits(iv.parse_bars(make_rows(closes), MORNING))
        self.assertEqual([k for _, k in fixed], [3])
        r = iv.analyze(make_rows(closes), MORNING)
        self.assertEqual(r["state"], "위")                                    # 보정하면 계속 상승 추세
        self.assertTrue(r["split_fixed"])

    def test_normal_big_move_is_not_a_split(self):
        closes = UP[:99] + [UP[98] * 0.7]                                    # -30% 하루 급락은 분할이 아님
        self.assertEqual(iv.adjust_splits(iv.parse_bars(make_rows(closes), MORNING))[1], [])

    def test_render_groups_and_transitions(self):
        res = {"AAA": iv.analyze(make_rows(UP), MORNING),
               "BBB": iv.analyze(make_rows(UP + [150, 110, 82]), MORNING),
               "CCC": iv.analyze(make_rows([300 - i for i in range(100)] + [250, 310, 380]), MORNING)}
        text = iv.render_lines(res, ["DDD"], MORNING)
        self.assertIn("구름 위 (2)", text)
        self.assertIn("구름 아래 (1)", text)
        self.assertIn("구름 위→아래 (이탈): BBB", text)
        self.assertIn("구름 아래→위 (돌파): CCC", text)
        self.assertIn("DDD", text)
        self.assertNotIn("BLOCKED", text)

    def test_section_uses_enabled_symbols_only_and_dedupes(self):
        cfg = {"global": {}, "strategies": {
            "a": {"enabled": True, "symbol": "AAA", "exchange": "NASDAQ"},
            "b": {"enabled": True, "symbol": "BBB", "exchange": "NYSE"},
            "c": {"enabled": False, "symbol": "CCC"},
            "d": {"enabled": True, "symbol": "AAA", "exchange": "NASDAQ"}}}
        p = Path(tempfile.mkdtemp()) / "c.json"
        p.write_text(json.dumps(cfg))
        calls = []

        def fetch(ex, sym):
            calls.append((ex, sym))
            return make_rows(UP)

        out = iv.section(p, fetch=fetch, now_ny=MORNING)
        self.assertEqual(sorted(calls), [("NASDAQ", "AAA"), ("NYSE", "BBB")])
        self.assertIn("AAA", out)
        self.assertNotIn("CCC", out)

    def test_section_never_raises(self):
        p = Path(tempfile.mkdtemp()) / "none.json"
        out = iv.section(p, fetch=lambda e, s: None, now_ny=MORNING)
        self.assertIn("계산하지 못했습니다", out)
        cfg = {"global": {}, "strategies": {"a": {"enabled": True, "symbol": "AAA"}}}
        p.write_text(json.dumps(cfg))
        out = iv.section(p, fetch=lambda e, s: (_ for _ in ()).throw(RuntimeError("x")), now_ny=MORNING)
        self.assertIn("AAA", out)                      # 실패한 종목은 '일봉 부족/미확인' 으로 표시


class ScoreTests(unittest.TestCase):
    def test_uptrend_scores_positive_and_downtrend_negative(self):
        up = iv.score_symbol(iv.analyze(make_rows([100 + 0.5 * i + (3 if i % 3 == 0 else 0) for i in range(150)]), MORNING))
        self.assertEqual(up["trend"], 1.0)                              # 구름 위 + EMA20>60 (150봉이라 200일선은 제외)
        dn = iv.score_symbol(iv.analyze(make_rows([300 - 0.8 * i + (3 if i % 3 == 0 else 0) for i in range(150)]), MORNING))
        self.assertEqual(dn["trend"], -1.0)
        self.assertGreater(up["raw"], dn["raw"])
        self.assertGreater(up["score"], dn["score"])

    def test_score_is_within_range_and_labelled(self):
        for closes in ([100 + i for i in range(150)], [300 - i for i in range(150)], [100 + (i % 7) for i in range(150)]):
            x = iv.score_symbol(iv.analyze(make_rows(closes), MORNING))
            self.assertTrue(-3 <= x["score"] <= 3)
            self.assertEqual(x["label"], iv.LABELS[x["score"]])

    def test_rsi_part_is_only_a_small_adjustment(self):
        hot = iv.score_symbol(iv.analyze(make_rows([100 + 2 * i for i in range(150)]), MORNING))
        cold = iv.score_symbol(iv.analyze(make_rows([400 - 2 * i for i in range(150)]), MORNING))
        self.assertEqual(hot["rsi_part"], -0.5)                         # 계속 올라 RSI 100 -> 과열 주의
        self.assertEqual(cold["rsi_part"], 0.5)                         # 계속 내려 RSI 0 -> 과매도

    def test_rounding_half_away_from_zero(self):
        self.assertEqual(iv._rint(0.5), 1)
        self.assertEqual(iv._rint(-0.5), -1)
        self.assertEqual(iv._rint(1.4), 1)
        self.assertEqual(iv._rint(-2.6), -3)

    def test_render_scores_sorted_with_pl_and_disclaimer(self):
        res = {"UPP": iv.analyze(make_rows([100 + 0.5 * i + (3 if i % 3 == 0 else 0) for i in range(150)]), MORNING),
               "DWN": iv.analyze(make_rows([300 - 0.8 * i + (3 if i % 3 == 0 else 0) for i in range(150)]), MORNING)}
        text = iv.render_scores(res, {"DWN": {"pl_rt": -8.25}}, MORNING)
        self.assertLess(text.index("UPP"), text.index("DWN"))           # 점수 높은 종목이 위
        self.assertIn("평단 대비 -8.2%", text)
        self.assertIn("참고용", text)
        self.assertNotIn("BLOCKED", text)
        self.assertEqual(iv.render_scores({}, {}, MORNING), "")

    def test_section_appends_scores_and_survives_holdings_failure(self):
        cfg = {"global": {}, "strategies": {"a": {"enabled": True, "symbol": "AAA", "exchange": "NASDAQ"}}}
        p = Path(tempfile.mkdtemp()) / "c.json"
        p.write_text(json.dumps(cfg))
        rows = make_rows([100 + 0.5 * i for i in range(150)])
        out = iv.section(p, fetch=lambda e, s: rows, now_ny=MORNING, holdings_fn=lambda: {"AAA": {"pl_rt": 3.0}})
        self.assertIn("종목별 종합 점수", out)
        self.assertIn("평단 대비 +3.0%", out)
        out2 = iv.section(p, fetch=lambda e, s: rows, now_ny=MORNING,
                          holdings_fn=lambda: (_ for _ in ()).throw(RuntimeError("x")))
        self.assertIn("구름 위", out2)                                    # 잔고 조회 실패해도 구름대 문단 유지


if __name__ == "__main__":
    unittest.main()
