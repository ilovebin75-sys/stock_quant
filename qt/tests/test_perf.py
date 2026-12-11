"""계좌별 성과 기록/리포트 테스트 (네트워크·실계좌 없음)."""
import json
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

from qt import perf
from qt.core.common import NY


def bal(sym, qty, ev, bk, pl, ev_krw="0", bk_krw="0"):
    return {"stk_cd": sym, "poss_qty": str(qty), "evlt_amt": ev, "frgn_stk_book_amt": bk, "pl_amt": pl,
            "evlt_amt_krw": ev_krw, "frgn_stk_book_amt_krw": bk_krw, "exch_rate": "1400", "crnc_code": "USD"}


def order(day, no, side, qty, px, t="230000", sym="QLD"):
    return {"ord_dt": day, "ord_no": no, "slby_tp_nm": side, "cntr_qty": str(qty), "cntr_uv": px,
            "stk_cd": sym, "stk_nm": sym, "crnc_code": "USD", "ord_time": t}


class FakeIO:
    """KiwoomIO 대역: 조회 명령만 흉내낸다. 주문 관련 명령이 오면 실패."""
    def __init__(self, balance, cash, hist):
        self.balance, self.cash, self.hist, self.calls = balance, cash, hist, []
        page = SimpleNamespace(body={"return_code": "0", "result_list": hist},
                               continuation=SimpleNamespace(has_next=False, next_key=None))
        self.client = SimpleNamespace(iterate_pages=lambda **kw: iter([page]))

    def _cli(self, *args, **kw):
        self.calls.append(args)
        if args == ("accounts", "balance"):
            return {"return_code": "0", "result_list": self.balance}
        if args == ("accounts", "cash"):
            return {"return_code": "0", "result_list": self.cash}
        raise AssertionError("unexpected call " + repr(args))


def snap(day, ev, bk, ur, realized=None):
    return {"day": day, "eval_usd": ev, "book_usd": bk, "unrealized_usd": ur, "eval_krw": None, "cash_usd": None,
            "realized_usd": realized}


def trade(buy="0", pnl="0"):
    return {"buy_usd": buy, "realized_usd": pnl}


class Summarize(unittest.TestCase):
    def test_totals_and_non_usd_excluded(self):
        rows = [bal("QLD", 10, "1100", "1000", "100", "1540000", "1400000"), bal("TQQQ", 5, "450", "500", "-50"),
                dict(bal("005930", 1, "70000", "60000", "10000"), crnc_code="KRW")]
        t, w = perf.summarize_balance(rows, [{"crnc_code": "USD", "fc_ord_alowa": "123.45"}])
        self.assertEqual((t["eval_usd"], t["book_usd"], t["unrealized_usd"], t["n_holdings"]), (D("1550"), D("1500"), D("50"), 2))
        self.assertEqual((t["cash_usd"], t["unrealized_krw"]), (D("123.45"), D("140000")))
        self.assertEqual(len(w), 1)

    def test_trades_by_day_moving_average(self):
        from qt.weekly_report import account_fills
        hist = [order("20261201", "1", "매수", 2, "100"), order("20261202", "2", "매수", 2, "110"),
                order("20261203", "3", "매도", 1, "120")]                  # 평균 105 -> +15
        t, w = perf.trades_by_day(account_fills(hist), {}, {"QLD": 3})
        self.assertEqual(t["20261203"]["pnl"], D("15"))
        self.assertEqual(t["20261202"]["buy"], D("220"))
        self.assertEqual(w, [])
        _, w2 = perf.trades_by_day(account_fills(hist), {}, {"QLD": 5})     # 잔고와 다르면 경고
        self.assertEqual(len(w2), 1)


class RecordDay(unittest.TestCase):
    def test_fallback_calendar(self):
        self.assertIsNone(perf.record_day(datetime(2026, 12, 10, 15, 59, tzinfo=NY)))
        self.assertEqual(perf.record_day(datetime(2026, 12, 10, 16, 5, tzinfo=NY)), "20261210")
        self.assertEqual(perf.record_day(datetime(2026, 12, 12, 9, 0, tzinfo=NY)), "20261211")   # 토 -> 금
        self.assertEqual(perf.record_day(datetime(2026, 12, 13, 9, 0, tzinfo=NY)), "20261211")   # 일 -> 금


class Report(unittest.TestCase):
    def test_daily_pnl_return_and_first_day(self):
        snaps = [snap("20261201", "1000", "900", "100"), snap("20261202", "1100", "950", "150"),
                 snap("20261203", "1000", "900", "100")]
        trades = {"20261202": trade(buy="50"), "20261203": trade(pnl="30")}
        r = perf.daily_rows(snaps, trades)
        self.assertIsNone(r[0]["pnl_usd"])
        self.assertEqual(r[1]["pnl_usd"], D("50"))                          # 평가이익 +50, 실현 0
        self.assertEqual(r[1]["ret"], D("50") / D("1050"))                  # 직전 평가 1000 + 매수 50
        self.assertEqual(r[2]["pnl_usd"], D("-20"))                         # 실현 +30, 평가이익 -50
        self.assertEqual(r[2]["ret"], D("-20") / D("1100"))

    def test_gap_day_trades_go_to_next_record(self):
        snaps = [snap("20261201", "1000", "900", "100"), snap("20261204", "1000", "900", "100")]
        r = perf.daily_rows(snaps, {"20261202": trade(pnl="10"), "20261203": trade(pnl="5")})
        self.assertEqual((r[1]["realized_usd"], r[1]["pnl_usd"]), (D("15"), D("15")))

    def test_aggregate_week_month_year(self):
        snaps = [snap("20261127", "1000", "1000", "0"), snap("20261130", "1100", "1000", "100"),   # 월(W49)
                 snap("20261201", "1210", "1000", "210"), snap("20261207", "1210", "1000", "210")]
        rows = perf.daily_rows(snaps, {})
        wk = perf.aggregate(rows, "week")
        self.assertEqual([w["period"] for w in wk], ["2026-W48", "2026-W49", "2026-W50"])
        self.assertIsNone(wk[0]["pnl_usd"])
        self.assertEqual(wk[1]["pnl_usd"], D("210"))
        self.assertEqual(wk[1]["ret"], D("0.21"))                           # 1.1 x 1.1 - 1
        self.assertEqual(wk[1]["unrealized_chg_usd"], D("210"))
        mo = perf.aggregate(rows, "month")
        self.assertEqual([(m["period"], m["pnl_usd"]) for m in mo], [("2026-11", D("100")), ("2026-12", D("110"))])
        self.assertEqual(mo[1]["ret"], D("0.1"))
        self.assertEqual(mo[1]["unrealized_rt"], D("0.21"))
        yr = perf.aggregate(rows, "year")
        self.assertEqual((yr[0]["pnl_usd"], yr[0]["ret"]), (D("210"), D("0.21")))
        self.assertIn("2026", perf.build_text("bin", yr, "year"))


class RecordFlow(unittest.TestCase):
    def test_collect_and_save_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg.json"
            cfg.write_text(json.dumps({"global": {"profile": "quant_x", "journal_path": str(Path(tmp) / "none.sqlite3")},
                                       "weekly": {"base_date": "20261201"}, "strategies": {}}))
            io = FakeIO([bal("QLD", 3, "360", "315", "45")], [{"crnc_code": "USD", "fc_ord_alowa": "10"}],
                        [order("20261201", "1", "매수", 2, "100"), order("20261202", "2", "매수", 2, "110"),
                         order("20261210", "3", "매도", 1, "120")])
            s, trades, since = perf.collect(str(cfg), "x", io=io, day="20261210")
            self.assertEqual((s["eval_usd"], s["unrealized_usd"], s["realized_usd"]), (D("360"), D("45"), D("15")))
            self.assertIsNone(s["warnings"])
            self.assertTrue(all(c[0] == "accounts" and c[1] in ("balance", "cash") for c in io.calls))
            self.assertFalse((Path(tmp) / "none.sqlite3").exists())             # 주문 저널을 만들지 않음
            con = perf.connect(str(Path(tmp) / "perf.sqlite3"))
            perf.save_snapshot(con, s)
            perf.save_trades(con, "x", trades, since)
            snaps, tr = perf.load(con, "x")
            self.assertEqual((len(snaps), snaps[0]["realized_usd"], tr["20261210"]["realized_usd"]), (1, "15", "15"))


if __name__ == "__main__":
    unittest.main()
