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


def bal_uv(sym, qty, uv, now):
    q, uv, now = D(qty), D(uv), D(now)
    return dict(bal(sym, qty, str(q * now), str(q * uv), str(q * (now - uv))), frgn_stk_book_uv=str(uv))


class Baseline(unittest.TestCase):
    def test_positions_from_balance(self):
        rows = [bal_uv("QLD", 111, "100", "110"), bal("TSLL", 0, "0", "0", "0"),
                dict(bal("SPCX", 4, "400", "360", "40")),                                 # 단가 없음 -> 매입금액/수량
                dict(bal_uv("PDD", 1, "1", "1"), crnc_code="HKD")]
        p = perf.positions_from_balance(rows)
        self.assertEqual(p, {"QLD": {"shares": 111, "avg_cost": D("100")}, "SPCX": {"shares": 4, "avg_cost": D("90")}})

    def test_sold_out_symbol_counts_as_zero(self):
        from qt.weekly_report import account_fills
        hist = [order("20261211", "1", "매도", 2, "120", sym="GOOGL")]
        _, w = perf.trades_by_day(account_fills(hist), {"GOOGL": {"shares": 2, "avg_cost": D("100")}}, {})
        self.assertEqual(w, [])                                    # 잔고 행 없음 = 0주 = 계산 수량 0 -> 경고 없음
        _, w = perf.trades_by_day(account_fills(hist), {"GOOGL": {"shares": 3, "avg_cost": D("100")}}, {})
        self.assertEqual(len(w), 1)
        self.assertIn("키움 잔고(0주)", w[0])
        self.assertNotIn("?", w[0])

    def test_oversold_part_excluded_from_realized(self):
        from qt.weekly_report import account_fills
        hist = [order("20261211", "1", "매도", 3, "120", sym="NFLX")]          # 알려진 보유 1주 @100
        t, w = perf.trades_by_day(account_fills(hist), {"NFLX": {"shares": 1, "avg_cost": D("100")}}, {})
        self.assertEqual((t["20261211"]["pnl"], t["20261211"]["sell"]), (D("20"), D("360")))
        self.assertIn("2주 더 매도됨", w[0])


class RecordFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.cfg = t / "cfg.json"
        self.cfg.write_text(json.dumps({"global": {"profile": "quant_x", "journal_path": str(t / "none.sqlite3")},
                                        "weekly": {"base_date": "20200101", "base_positions": {"QLD": {"shares": 999}}},
                                        "strategies": {}}))
        self.con = perf.connect(str(t / "perf.sqlite3"))
        self.cash = [{"crnc_code": "USD", "fc_ord_alowa": "10"}]

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def record(self, day, balance, hist):
        io = FakeIO(balance, self.cash, hist)
        s, trades, since = perf.collect(str(self.cfg), "x", io=io, day=day, baseline=perf.baseline_of(self.con, "x", day))
        perf.save_snapshot(self.con, s)
        if trades is not None:
            perf.save_trades(self.con, "x", trades, since)
        return s, trades, io

    def test_first_day_is_baseline_then_realized_from_balance(self):
        old = [order("20250101", "9", "매수", 5, "50"), order("20261210", "8", "매수", 1, "100")]   # 기준일까지는 무시
        s, trades, io = self.record("20261210", [bal_uv("QLD", 111, "100", "110"), bal_uv("TSLL", 408, "10", "11")], old)
        self.assertIsNone(trades)
        self.assertIsNone(s["realized_usd"])
        self.assertIn("첫 기록일", s["warnings"])
        self.assertEqual(io.calls, [("accounts", "balance"), ("accounts", "cash")])    # 기준일은 주문내역 조회 안 함
        self.assertFalse((Path(self.tmp.name) / "none.sqlite3").exists())                # 주문 저널을 만들지 않음
        hist = old + [order("20261211", "1", "매도", 11, "120"),                          # QLD (120-100) x 11 = +220
                      order("20261211", "2", "매수", 8, "12", sym="TSLL"),
                      order("20261211", "3", "매도", 2, "300", sym="NFLX")]               # 기준 잔고에 없음 -> 경고
        s, trades, _ = self.record("20261211", [bal_uv("QLD", 100, "100", "111"), bal_uv("TSLL", 416, "10", "11")], hist)
        self.assertEqual(s["realized_usd"], D("220"))                                    # 설정 base_positions(999주) 무시
        self.assertEqual(set(trades), {"20261211"})
        self.assertEqual(trades["20261211"]["buy"], D("96"))
        w = s["warnings"].splitlines()
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith("NFLX") and "키움 잔고(0주)" in w[0])
        snaps, tr = perf.load(self.con, "x")
        self.assertEqual([x["day"] for x in snaps], ["20261210", "20261211"])
        rows = perf.daily_rows(snaps, tr)
        self.assertEqual(rows[1]["realized_usd"], D("220"))
        self.assertEqual(rows[1]["pnl_usd"], D("220") + D(snaps[1]["unrealized_usd"]) - D(snaps[0]["unrealized_usd"]))

    def test_overwrite_first_day_rebaselines(self):
        self.record("20261210", [bal_uv("QLD", 1, "100", "110")], [])
        self.assertIsNone(perf.baseline_of(self.con, "x", "20261210"))                   # 같은 날 덮어쓰면 다시 기준일
        self.assertEqual(perf.baseline_of(self.con, "x", "20261211")[0], "20261210")


if __name__ == "__main__":
    unittest.main()
