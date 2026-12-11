"""계좌별 성과 기록/리포트 테스트 (네트워크·실계좌 없음)."""
import json
import sqlite3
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


def order(day, no, side, qty, px, t="230000", sym="QLD", ord_qty=None):
    """키움 주문내역 행. qty = 누적 체결수량(cntr_qty), ord_qty = 주문수량(기본 qty)."""
    return {"ord_dt": day, "ord_no": no, "slby_tp_nm": side, "cntr_qty": str(qty), "cntr_uv": px,
            "ord_qty": str(qty if ord_qty is None else ord_qty),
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


class NewFills(unittest.TestCase):
    def test_only_increase_since_previous_record(self):
        prev = perf.order_state([order("20261211", "1", "매수", 0, "0", ord_qty=5),          # 기준 때 미체결
                                 order("20261211", "2", "매수", 2, "10", ord_qty=5),         # 기준 때 2주 부분체결
                                 order("20261210", "3", "매도", 4, "20")])                    # 기준 때 이미 전량 체결
        hist = [order("20261211", "1", "매수", 5, "100", ord_qty=5),                         # 기준 뒤 체결 -> 5주
                order("20261211", "2", "매수", 5, "11.2", ord_qty=5),                        # 3주 추가, 단가 (56-20)/3 = 12
                order("20261210", "3", "매도", 4, "20"),                                     # 이미 반영 -> 제외
                order("20261212", "4", "매도", 1, "30", t="01:00:00")]                        # 기준 뒤 새 주문 (날짜 무관)
        f, w = perf.new_fills(hist, prev)
        self.assertEqual(w, [])
        self.assertEqual(sorted((x["no"], x["qty"], x["price"]) for x in f),
                         [("1", 5, D("100")), ("2", 3, D("12")), ("4", 1, D("30"))])

    def test_same_order_no_other_day_or_symbol_is_different(self):
        prev = perf.order_state([order("20261210", "1", "매수", 1, "10")])
        f, _ = perf.new_fills([order("20261210", "1", "매수", 1, "10"), order("20261211", "1", "매수", 1, "10"),
                               order("20261210", "1", "매수", 1, "10", sym="TQQQ")], prev)
        self.assertEqual(len(f), 2)


def fl(sym, side, qty, px, no="1"):
    f, _ = perf.new_fills([order("20261211", no, side, qty, px, sym=sym)], {})
    return dict(f[0], day="20261211")


class Positions(unittest.TestCase):
    def test_positions_from_balance(self):
        rows = [bal_uv("QLD", 111, "100", "110"), bal("TSLL", 0, "0", "0", "0"),
                dict(bal("SPCX", 4, "400", "360", "40")),                                 # 단가 없음 -> 매입금액/수량
                dict(bal_uv("PDD", 1, "1", "1"), crnc_code="HKD")]
        p = perf.positions_from_balance(rows)
        self.assertEqual(p, {"QLD": {"shares": 111, "avg_cost": D("100")}, "SPCX": {"shares": 4, "avg_cost": D("90")}})

    def test_sold_out_symbol_counts_as_zero(self):
        _, w = perf.trades_by_day([fl("GOOGL", "매도", 2, "120")], {"GOOGL": {"shares": 2, "avg_cost": D("100")}}, {})
        self.assertEqual(w, [])                                    # 잔고 행 없음 = 0주 = 계산 수량 0 -> 경고 없음
        _, w = perf.trades_by_day([fl("GOOGL", "매도", 2, "120")], {"GOOGL": {"shares": 3, "avg_cost": D("100")}}, {})
        self.assertEqual(len(w), 1)
        self.assertIn("수량 불일치 - 계산 1주 / 키움 잔고 0주 (차이 +1주)", w[0])

    def test_oversold_part_excluded_and_clear_wording_when_equal(self):
        t, w = perf.trades_by_day([fl("NFLX", "매도", 3, "120")], {"NFLX": {"shares": 1, "avg_cost": D("100")}}, {})
        self.assertEqual((t["20261211"]["pnl"], t["20261211"]["sell"]), (D("20"), D("360")))
        self.assertIn("수량은 키움과 같음(0주)", w[0])
        self.assertNotIn("불일치", w[0])

    def test_symbol_without_fills_still_checked(self):
        _, w = perf.trades_by_day([], {"QLD": {"shares": 10, "avg_cost": D("1")}}, {"QLD": 10, "SPCX": 5})
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith("SPCX: 수량 불일치 - 계산 0주 / 키움 잔고 5주"))


class RecordFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.cfg = t / "cfg.json"
        self.cfg.write_text(json.dumps({"global": {"profile": "quant_x", "journal_path": str(t / "none.sqlite3")},
                                        "weekly": {"base_positions": {"QLD": {"shares": 999}}}, "strategies": {}}))
        self.db = str(t / "perf.sqlite3")
        self.con = perf.connect(self.db)
        self.cash = [{"crnc_code": "USD", "fc_ord_alowa": "10"}]

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def record(self, day, balance, hist, now_ny):
        io = FakeIO(balance, self.cash, hist)
        prev = perf.prev_snapshot(self.con, "x", day)
        s, trades = perf.collect(str(self.cfg), "x", io=io, day=day, now_ny=now_ny, prev=prev)
        perf.save_snapshot(self.con, s)
        if trades is not None:
            perf.save_trades(self.con, "x", trades, after=prev["day"], upto=day)
        return s, trades, io

    def test_order_placed_before_baseline_filled_after_is_counted(self):
        """지난 시험 상황 재현: 기준 기록(한국 12/11 19:34) 전에 낸 주문이 그날 밤 정규장에서 체결 -> 포함.
        기준 전에 이미 체결된 주문(자정 이후 한국 날짜로 찍힌 12/10 정규장 매도 포함) -> 제외."""
        before = [order("20261211", "8", "매도", 2, "300", t="01:10:00", sym="GOOGL"),      # 12/10 정규장, 이미 체결
                  order("20261211", "11", "매수", 0, "0", t="18:30:00", sym="TQQQ", ord_qty=7),  # 예약/프리장 주문, 미체결
                  order("20261211", "12", "매수", 3, "50", t="19:00:00", ord_qty=9)]           # 부분체결 3/9
        s, trades, io = self.record("20261210", [bal_uv("QLD", 111, "100", "110"), bal_uv("TQQQ", 205, "40", "41")],
                                    before, datetime(2026, 12, 11, 5, 34, tzinfo=NY))
        self.assertIsNone(trades)
        self.assertIsNone(s["realized_usd"])
        self.assertIn("첫 기록일", s["warnings"])
        self.assertIn("20261211|11|TQQQ", json.loads(s["raw_orders"])["seen"])
        self.assertTrue(all(c[0] == "accounts" and c[1] in ("balance", "cash") for c in io.calls))
        self.assertFalse((Path(self.tmp.name) / "none.sqlite3").exists())                # 주문 저널을 만들지 않음
        after = [order("20261211", "8", "매도", 2, "300", t="01:10:00", sym="GOOGL"),
                 order("20261211", "11", "매수", 7, "42", t="18:30:00", sym="TQQQ", ord_qty=7),   # 기준 뒤 체결 7주
                 order("20261211", "12", "매수", 9, "52", t="19:00:00", ord_qty=9),             # +6주 @ (468-150)/6 = 53
                 order("20261212", "13", "매도", 11, "120", t="05:55:00")]
        s, trades, _ = self.record("20261211", [bal_uv("QLD", 106, "100.5", "111"), bal_uv("TQQQ", 212, "40.07", "41")],
                                   after, datetime(2026, 12, 11, 16, 40, tzinfo=NY))
        qld_avg = (D(111) * 100 + 6 * D(53)) / 117
        self.assertEqual(trades["20261211"]["buy"], D(7 * 42) + 6 * D(53))
        self.assertEqual(s["realized_usd"], (120 - qld_avg) * 11)
        self.assertIsNone(s["warnings"])                                                 # 수량 모두 일치

    def test_next_day_starts_from_previous_kiwoom_balance(self):
        self.record("20261210", [bal_uv("QLD", 10, "100", "100")], [], datetime(2026, 12, 10, 17, 0, tzinfo=NY))
        self.record("20261211", [bal_uv("QLD", 10, "100", "100")], [], datetime(2026, 12, 11, 17, 0, tzinfo=NY))
        # 12/14: 직전 기록(12/11) 잔고 10주 @100 에서 출발, 그 뒤 새 체결만 계산
        s, trades, _ = self.record("20261214", [bal_uv("QLD", 5, "100", "100")],
                                   [order("20261215", "1", "매도", 5, "110", t="01:00:00")], datetime(2026, 12, 14, 17, 0, tzinfo=NY))
        self.assertEqual((s["realized_usd"], set(trades)), (D("50"), {"20261214"}))
        rows = perf.daily_rows(*perf.load(self.con, "x"))
        self.assertEqual(rows[2]["realized_usd"], D("50"))

    def test_old_record_without_orders_warns(self):
        perf.save_snapshot(self.con, {"account": "x", "day": "20261210", "recorded_utc": "2026-12-11T10:34:00+00:00",
                                      "raw_balance": "[]"})
        s, trades, _ = self.record("20261211", [], [], datetime(2026, 12, 11, 17, 0, tzinfo=NY))
        self.assertIsNone(trades)
        self.assertIn("예전 방식 기록", s["warnings"])

    def test_old_db_file_gets_new_column(self):
        con = sqlite3.connect(str(Path(self.tmp.name) / "old.sqlite3"))
        con.executescript(perf.SCHEMA.replace(" raw_orders TEXT,", ""))
        con.close()
        c = perf.connect(str(Path(self.tmp.name) / "old.sqlite3"))
        self.assertIn("raw_orders", {r[1] for r in c.execute("PRAGMA table_info(snapshots)")})
        c.close()


if __name__ == "__main__":
    unittest.main()
