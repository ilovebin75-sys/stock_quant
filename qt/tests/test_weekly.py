"""주간 매매실적 리포트 테스트 (네트워크·실계좌 없음)."""
import unittest
from datetime import date
from decimal import Decimal as D

from qt.weekly_report import build_text, fills_of, realize, summarize, unconfirmed, week_range


def it(day, slot, side, qty, filled=0, price=None, state="FILLED", no="1", t="T"):
    return {"intent_key": f"x:{day}:{slot}", "trading_day": day, "slot": slot, "side": side, "qty": qty,
            "filled_qty": filled, "fill_price": price, "state": state, "broker_order_no": no,
            "sent_utc": f"{day}{t}", "created_utc": f"{day}{t}"}


class WeekRange(unittest.TestCase):
    def test_sat_sun_same_week(self):
        self.assertEqual(week_range(date(2026, 11, 21)), (date(2026, 11, 16), date(2026, 11, 20)))
        self.assertEqual(week_range(date(2026, 11, 22)), (date(2026, 11, 16), date(2026, 11, 20)))

    def test_weekday_previous_week(self):
        self.assertEqual(week_range(date(2026, 11, 16)), (date(2026, 11, 9), date(2026, 11, 13)))
        self.assertEqual(week_range(date(2026, 11, 20)), (date(2026, 11, 9), date(2026, 11, 13)))


class Calc(unittest.TestCase):
    def test_kiwoom_overrides_journal(self):
        rows = [it("20261113", "A", "BUY", 1, 0, None, "ACKED", "77")]
        hist = [{"ord_dt": "20261113", "ord_no": "77", "cntr_qty": "1", "cntr_uv": "300.50"}]
        f = fills_of(rows, hist)
        self.assertEqual((f[0]["qty"], f[0]["price"], f[0]["src"]), (1, D("300.50"), "키움"))
        self.assertEqual(unconfirmed(rows, hist, "20261109", "20261113"), [])
        self.assertEqual(len(unconfirmed(rows, [], "20261109", "20261113")), 1)

    def test_realized_pnl_moving_average(self):
        rows = [it("20261110", "A", "BUY", 1, 1, "100"),           # 시드 1주 @ 80 -> 2주 avg 90
                it("20261111", "S", "SELL", 1, 1, "120", t="a"),   # +30
                it("20261112", "S", "SELL", 1, 1, "85", t="a")]    # -5
        fills = realize(fills_of(rows, []), 1, D("80"))
        x = summarize("QQQM", fills, "20261109", "20261113")
        self.assertEqual((x["buy_n"], x["buy_amt"], x["sell_n"], x["sell_amt"]), (1, D("100"), 2, D("205")))
        self.assertEqual((x["profit"], x["loss"], x["pnl"], x["sell_cost"]), (D("30"), D("-5"), D("25"), D("180")))
        txt = build_text("20261109", "20261113", [x], [], __import__("datetime").datetime(2026, 11, 14, 8))
        self.assertIn("총 투입금액   $100.00", txt)
        self.assertIn("총 손익금액   +$25.00", txt)
        self.assertIn("수익률        +13.89%", txt)

    def test_outside_week_excluded_but_counts_for_avg(self):
        rows = [it("20261105", "A", "BUY", 1, 1, "50"), it("20261110", "S", "SELL", 1, 1, "60")]
        x = summarize("Q", realize(fills_of(rows, []), 0, D("0")), "20261109", "20261113")
        self.assertEqual((x["buy_n"], x["sell_n"], x["pnl"]), (0, 1, D("10")))


class _Page:
    def __init__(self, rows):
        self.body = {"return_code": 0, "result_list": rows}
        self.continuation = type("C", (), {"has_next": False, "next_key": None})()


class FakeIO:
    def __init__(self, rows, bal):
        self.rows, self.bal = rows, bal
        self.client = self

    def iterate_pages(self, **kw):
        self.body = kw["body"]
        yield _Page(self.rows)

    def _cli(self, *a, **k):
        return {"result_list": [{"stk_cd": s, "poss_qty": str(q)} for s, q in self.bal.items()]}


def krow(day, no, sym, side, qty, px, tm="23:40:00"):
    return {"ord_dt": day, "ord_no": no, "stk_cd": sym, "stk_nm": sym + " ETF", "slby_tp_nm": side,
            "ord_qty": str(qty), "cntr_qty": str(qty), "cntr_uv": str(px), "crnc_code": "USD", "ord_time": tm}


class Account(unittest.TestCase):
    def setUp(self):
        import json, tempfile
        from pathlib import Path
        from qt.core import journal
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.db = str(d / "j.sqlite3")
        journal.initialize(self.db)
        cfg = {"global": {"journal_path": self.db},
               "strategies": {"qqqm": {"symbol": "QQQM", "history_start": "20261105"}},
               "weekly": {"base_positions": {"AAPL": {"shares": 2, "avg_cost": "200"}}}}
        self.cfg = str(d / "c.json")
        Path(self.cfg).write_text(json.dumps(cfg))
        import sqlite3
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO intents(intent_key,strategy_id,symbol,trading_day,slot,side,qty,order_type,limit_price,"
                    "state,broker_order_no,created_utc,updated_utc) VALUES('qqqm:20261112:A','qqqm','QQQM','20261112',"
                    "'A','BUY',1,'LOC','310','ACKED','A1','x','x')")
        con.commit(); con.close()

    def tearDown(self):
        self.dir.cleanup()

    def test_all_symbols_manual_and_auto(self):
        from qt.weekly_report import collect_account
        rows = [krow("20261105", "Q0", "QQQM", "매수", 1, 276),
                krow("20261112", "A1", "QQQM", "매수", 1, 284, "05:30:00"),     # 자동 (저널 주문번호), 새벽 = 장 마감
                krow("20261112", "M1", "QQQM", "매도", 1, 290, "23:50:00"),     # 수동, 같은 날 저녁 = 먼저
                krow("20261113", "M2", "AAPL", "매도", 1, 230),                 # 기준일 이전 보유 (base_positions)
                krow("20261113", "M3", "TSLA", "매수", 2, 100)]
        items, warns = collect_account(self.cfg, "20261109", "20261113", FakeIO(rows, {"QQQM": 1, "AAPL": 1, "TSLA": 2}))
        by = {x["symbol"]: x for x in items}
        self.assertEqual(set(by), {"QQQM", "AAPL", "TSLA"})
        self.assertEqual(by["QQQM"]["pnl"], D("14"))            # 저녁 매도가 새벽 매수보다 먼저: 290 - 276
        self.assertEqual(by["AAPL"]["pnl"], D("30"))
        self.assertEqual((by["TSLA"]["buy_n"], by["TSLA"]["buy_amt"]), (1, D("200")))
        hows = {f["no"]: f["how"] for x in items for f in x["fills"]}
        self.assertEqual((hows["A1"], hows["M1"]), ("자동", "수동"))
        self.assertEqual(warns, [])

    def test_missing_base_position_warns(self):
        from qt.weekly_report import collect_account
        rows = [krow("20261113", "M9", "NVDA", "매도", 1, 150)]
        items, warns = collect_account(self.cfg, "20261109", "20261113", FakeIO(rows, {"NVDA": 4}))
        self.assertEqual(len(warns), 1)
        self.assertIn("NVDA", warns[0])


class KstWeek(unittest.TestCase):
    def test_saturday_8am_kst_reports_this_week(self):
        """토 08:00 KST = 뉴욕 금 19:00. 이번 주(월~금)를 보내야 한다."""
        import json, tempfile
        from datetime import datetime
        from pathlib import Path
        from unittest import mock
        from zoneinfo import ZoneInfo
        import qt.weekly_report as w
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"global": {"journal_path": str(Path(d) / "j.sqlite3")}, "strategies": {}}))
            sat = datetime(2026, 11, 21, 8, 0, tzinfo=ZoneInfo("Asia/Seoul"))
            fake = mock.Mock(wraps=datetime); fake.now = lambda tz=None: sat.astimezone(tz) if tz else sat
            with mock.patch.object(w, "datetime", fake):
                subject, body = w.render(str(cfg), source="journal", use_broker=False)
        self.assertIn("11/16~11/20", subject)
        self.assertIn("2026-11-16(월) ~ 2026-11-20(금)", body)


if __name__ == "__main__":
    unittest.main()
