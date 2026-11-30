"""일목균형표 + MACD 전략 테스트 (공통 엔진/안전검사는 test_core 에서 검증, 여기선 규칙만)."""
import math
import unittest
from datetime import date, timedelta
from decimal import Decimal

from qt.core import journal
from qt.core.common import Blocked
from qt.core.engine import run_strategy
from qt.core.indicators import compute_trend
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.strategies.ichimacd import conditions, entry_ok, exit_hit, ichimoku, DEFAULT_ENTRY
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeTransport, at
from qt.tests.test_qld import QSession

ENTRY = DEFAULT_ENTRY


def series(fn, n=320, last=date(2026, 11, 10)):
    """(날짜, 고가, 저가, 종가) 평일 n개. fn(i) = 종가."""
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    out = []
    for i, x in enumerate(days):
        c = Decimal(f"{fn(i):.4f}")
        out.append((x.strftime("%Y%m%d"), c + Decimal("0.30"), c - Decimal("0.30"), c))
    return out


def conds(hlc, p=None):
    return conditions([x[1] for x in hlc], [x[2] for x in hlc], [x[3] for x in hlc], p)


def find_prefix(fn, pred, n=320):
    """pred(cond) 를 만족하는 마지막 봉이 나오도록 앞부분만 잘라 쓴다 (날짜는 2026-11-10 로 끝나게 다시 붙임)."""
    full = series(fn, n)
    cs = conds(full)
    for k in range(len(full), 100, -1):
        if cs[k - 1] is not None and pred(cs[k - 1]):
            vals = [fn(i) for i in range(k)]
            return series(lambda i: vals[i], k)
    raise AssertionError("조건을 만족하는 구간이 없음")


UP = lambda i: 30 + i * 0.05 + 0.6 * math.sin(i / 6)                       # 완만한 상승 + 작은 파동
UP_THEN_CRASH = lambda i: 30 + i * 0.05 if i < 260 else 43 - (i - 260) * 0.6
UP_THEN_DIP = lambda i: 30 + i * 0.08 if i < 300 else 30 + 299 * 0.08 - (i - 299) * 0.15


def isc(shares=0, avg="0", **params):
    base = {"budget_usd": "1000", "entry_require": ENTRY, "exit_any": ["below_cloud"],
            "o_start_ny": "09:30", "o_end_ny": "09:45", "o_ref_multiplier": "1.03", "x_ref_multiplier": "0.97"}
    return {"enabled": True, "module": "ichimacd", "symbol": "QQQ", "exchange": "NASDAQ",
            "max_order_notional_usd": "1500", "history_start": "20200101", "sell_enabled": True,
            "initial_position": {"shares": shares, "avg_cost": avg}, "params": {**base, **params}}


class IIO(FakeIO):
    def __init__(self, hlc, **kw):
        kw.setdefault("ask", "40.00"); kw.setdefault("last", "40.00"); kw.setdefault("cash", "5000"); kw.setdefault("qty", 0)
        super().__init__(**kw)
        self.hlc, self.trend_calls = hlc, 0

    def trend(self, strategy):
        self.trend_calls += 1
        if self.hlc is None:
            return None
        return {"previous_close": self.hlc[-1][3], "closes": [(d, c) for d, _, _, c in self.hlc], "hlc": self.hlc}


# ---------------------------------------------------------------------------------------------
class Indicators(unittest.TestCase):
    def test_ichimoku_matches_pandas_definition(self):
        import pandas as pd
        hlc = series(UP, 200)
        h, l, c = (pd.Series([float(x[k]) for x in hlc]) for k in (1, 2, 3))
        tk = (h.rolling(9).max() + l.rolling(9).min()) / 2
        kj = (h.rolling(26).max() + l.rolling(26).min()) / 2
        sa = ((tk + kj) / 2).shift(26)
        sb = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
        ich = ichimoku([x[1] for x in hlc], [x[2] for x in hlc], [x[3] for x in hlc])
        for i in (77, 120, 199):
            self.assertAlmostEqual(float(ich[i]["tenkan"]), tk[i], places=9)
            self.assertAlmostEqual(float(ich[i]["kijun"]), kj[i], places=9)
            self.assertAlmostEqual(float(ich[i]["cloud_top"]), max(sa[i], sb[i]), places=9)
            self.assertAlmostEqual(float(ich[i]["cloud_bottom"]), min(sa[i], sb[i]), places=9)
            self.assertEqual(ich[i]["chikou_ok"], c[i] > c[i - 26])

    def test_warmup_is_none_then_cloud_exists(self):
        cs = conds(series(UP, 120))
        self.assertTrue(all(x is None for x in cs[:77]))         # 52 + 26 - 1 = 77 봉째부터 구름
        self.assertIsNotNone(cs[77])

    def test_entry_and_exit_helpers(self):
        self.assertFalse(entry_ok(None)); self.assertEqual(exit_hit(None), [])
        c = {k: True for k in ENTRY}
        self.assertTrue(entry_ok(c, ENTRY))
        self.assertFalse(entry_ok({**c, "chikou": False}, ENTRY))
        self.assertEqual(exit_hit({"below_kijun": True, "below_cloud": False, "macd_dead": True},
                                  ["below_cloud", "macd_dead"]), ["macd_dead"])

    def test_compute_trend_exposes_hlc_and_none_when_high_missing(self):
        hlc = series(UP, 120)
        rows = [{"dt": d, "cur_prc": str(c), "high_pric": str(h), "low_pric": str(lo)} for d, h, lo, c in reversed(hlc)]
        tr = compute_trend(rows, date(2026, 11, 11))
        self.assertEqual(tr["hlc"], hlc)
        rows[5].pop("high_pric")
        tr = compute_trend(rows, date(2026, 11, 11))
        self.assertIsNone(tr["hlc"])
        self.assertEqual(len(tr["closes"]), 120)                  # 기존 전략용 값은 그대로


# ---------------------------------------------------------------------------------------------
class Engine(Base):
    def go(self, s, io, now=None, live=False):
        return run_strategy(load_strategy("qqq_im", s), s, G, self.db, QSession(1), io, now or at(9, 31), live=live,
                            transport=FakeTransport(), arm_token=ARM if live else None)

    def test_buy_when_all_entry_conditions_true(self):
        hlc = find_prefix(UP, lambda c: entry_ok(c, ENTRY))
        rep = self.go(isc(), IIO(hlc))
        o = {x["slot"]: x for x in rep["orders"]}["O"]
        self.assertEqual((o["type"], o["price"], o["qty"]), ("LIMIT", "41.20", 24))   # 40 x 1.03, floor(1000/41.2)
        self.assertEqual(rep["signals"][0]["signal"], "ICHIMACD_STATE")

    def test_max_qty_and_budget_too_small(self):
        hlc = find_prefix(UP, lambda c: entry_ok(c, ENTRY))
        self.assertEqual({x["slot"]: x for x in self.go(isc(max_qty=3), IIO(hlc))["orders"]}["O"]["qty"], 3)
        self.assertEqual(self.go(isc(budget_usd="30"), IIO(hlc))["orders"], [])

    def test_no_buy_when_one_condition_false(self):
        hlc = find_prefix(UP, lambda c: c["above_cloud"] and not c["macd_golden"])
        self.assertEqual(self.go(isc(), IIO(hlc))["orders"], [])

    def test_full_sell_below_cloud(self):
        hlc = find_prefix(UP_THEN_CRASH, lambda c: c["below_cloud"])
        rep = self.go(isc(shares=10, avg="35"), IIO(hlc, qty=10))
        o = {x["slot"]: x for x in rep["orders"]}["X"]
        self.assertEqual((o["qty"], o["price"]), (10, "38.78"))       # bid 39.98 x 0.97
        self.assertNotIn("O", {x["slot"] for x in rep["orders"]})

    def test_holding_and_no_exit_means_no_order(self):
        hlc = find_prefix(UP, lambda c: entry_ok(c, ENTRY))
        self.assertEqual(self.go(isc(shares=5, avg="35"), IIO(hlc, qty=5))["orders"], [])

    def test_half_sell_on_macd_dead_once_per_entry(self):
        hlc = find_prefix(UP_THEN_DIP, lambda c: c["macd_dead"] and c["above_cloud"])
        s = isc(shares=10, avg="35", half_on="macd_dead")
        rep = self.go(s, IIO(hlc, qty=10))
        self.assertEqual({x["slot"]: x["qty"] for x in rep["orders"]}, {"H": 5})
        journal.initialize(self.db)                               # 절반 매도가 이미 체결됐으면 다시 내지 않음
        k = journal.reserve(self.db, strategy_id="qqq_im", symbol="QQQ", trading_day="20261110",
                            plan=OrderPlan("H", "SELL", 5, "LIMIT", Decimal("40"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000777", expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price="40.00")
        journal.set_state(self.db, k, "FILLED", filled_qty=5)
        io = IIO(hlc, qty=5)
        io.rows = [{"ord_dt": "20261110", "ord_no": "000000777", "stk_cd": "QQQ", "slby_tp_nm": "매도",
                    "ord_qty": "5", "cntr_qty": "5", "ord_remnq": "0", "cntr_uv": "40.00"}]
        rep = self.go(s, io)
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual(rep["preflight"]["shares"], 5)
        self.assertEqual(rep["orders"], [])                       # 절반 매도 완료 -> 남은 5주는 전량 매도 조건까지 보유

    def test_outside_window_no_fetch_no_order(self):
        io = IIO(series(UP))
        rep = self.go(isc(), io, at(10, 0))
        self.assertEqual((io.trend_calls, rep["orders"]), (0, []))

    def test_no_hlc_means_no_order(self):
        rep = self.go(isc(), IIO(None))
        self.assertEqual(rep["orders"], [])
        self.assertEqual(rep["signals"][0]["signal"], "ICHIMACD_TREND_DATA_UNAVAILABLE")

    def test_trend_including_today_blocked(self):
        hlc = series(UP) + [("20261111", Decimal("50"), Decimal("49"), Decimal("49.5"))]
        with self.assertRaises(Blocked):
            self.go(isc(), IIO(hlc))

    def test_bad_settings_blocked(self):
        hlc = find_prefix(UP, lambda c: entry_ok(c, ENTRY))
        for bad in ({"entry_require": []}, {"entry_require": ["golden"]}, {"exit_any": ["kijun"]},
                    {"half_on": "below"}, {"max_qty": "3"}):
            with self.assertRaises(Blocked, msg=str(bad)):
                self.go(isc(**bad), IIO(hlc))


if __name__ == "__main__":
    unittest.main()
