"""SSO VIX 분할매수(폐장 30분 전 VIX 값 기준): 20/25/30 단계별 1회 매수(단계당 100만원), 15 이하 전량 매도."""
import json
import unittest
from datetime import datetime, timedelta
from decimal import Decimal

from qt.core import journal, vixfeed
from qt.core.common import NY, Blocked
from qt.core.engine import run_strategy
from qt.core.types import Ctx, OrderPlan
from qt.strategies import load_strategy
from qt.strategies.sso_vix import cycle_tiers
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeSession, FakeTransport, at


def quote(v, now, age=3, src="cboe"):
    return {"value": v, "time": now - timedelta(minutes=age), "source": src}


class VIO(FakeIO):
    """vix: 숫자면 now 기준 3분 전 값, dict 면 그대로, None 이면 조회 실패(예외)."""
    def __init__(self, vix=None, **kw):
        super().__init__(**kw)
        self.v = vix

    def vix_now(self, strategy, now_ny, max_age_min=20):
        if self.v is None:
            raise Blocked("VIX_QUOTE_UNAVAILABLE")
        return quote(self.v, now_ny) if isinstance(self.v, (int, float)) else self.v


def vc(shares=0, **params):
    return {"enabled": True, "symbol": "SSO", "exchange": "NYSE", "max_order_notional_usd": "800", "sell_enabled": True,
            "history_start": "20261105", "initial_position": {"shares": shares, "avg_cost": "60.00" if shares else "0"},
            "params": {"fx_krw_per_usd": "1450", **params}}


def ctx_for(vix, shares=0, rows=None, fx=None, now=None, ask="60", bid="59.98", existing=()):
    now = now or at(15, 35)
    return Ctx(now_ny=now, session_open=at(9, 30), session_close=at(16, 0), cycle_no=1, cycle_day=1, shares=shares,
               avg_cost=Decimal("60"), ask=Decimal(ask), bid=Decimal(bid), last_price=Decimal(ask), history_rows=rows or [],
               existing_slots_today=set(existing), vix_now=None if vix is None else quote(vix, now), fx_krw_per_usd=fx)


class SsoVix(Base):
    def go(self, vix, shares=0, now=None, rows=None, live=False, tr=None, ask="60.00", **params):
        s = vc(shares, **params)
        io = VIO(vix, qty=shares, ask=ask, last=ask, avg="60.00" if shares else None, cash="5000", rows=rows or [])
        return run_strategy(load_strategy("sso_vix", s), s, G, self.db, FakeSession(), io, now or at(15, 35), live=live,
                            transport=tr or FakeTransport(), arm_token=ARM if live else None)

    def test_below_first_tier_no_order(self):
        rep = self.go(18)
        self.assertEqual(rep["orders"], [])
        self.assertEqual(rep["signals"][0]["action"], None)

    def test_tier1_buys_max_shares_for_one_million(self):
        rep = self.go(21)
        o = {x["slot"]: x for x in rep["orders"]}
        self.assertEqual(list(o), ["T1"])
        self.assertEqual((o["T1"]["type"], o["T1"]["price"], o["T1"]["qty"]), ("LIMIT", "61.80", 11))     # 1,000,000 / (60 x 1450) = 11.49 -> 11

    def test_vix_30_first_day_buys_once_and_consumes_all_tiers(self):
        rep = self.go(31)
        o = rep["orders"]
        self.assertEqual([x["slot"] for x in o], ["T3"])                                              # 하루 최대 100만원, 1~3단계 소진
        self.assertEqual(o[0]["qty"], 11)
        self.assertIn("모두 소진", rep["signals"][0]["action"])
        rows = [{"slot": "T3", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261110"}]
        self.assertEqual(cycle_tiers(rows, "20261111"), {1, 2, 3})
        st = load_strategy("sso_vix", vc(0))
        self.assertEqual(st.plan_orders(ctx_for(35, shares=11, rows=rows)), [])                       # 이후 추가 매수 없음
        self.assertEqual(st.plan_orders(ctx_for(22, shares=11, rows=rows)), [])

    def test_two_tiers_reached_together_after_t1(self):
        st = load_strategy("sso_vix", vc(0))
        r1 = [{"slot": "T1", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261110"}]
        p = st.plan_orders(ctx_for(31, shares=11, rows=r1))
        self.assertEqual([x.slot for x in p], ["T3"])                                                 # T2·T3 동시 도달 -> 한 번만
        self.assertEqual([x.slot for x in st.plan_orders(ctx_for(26, shares=11, rows=r1))], ["T2"])   # 25~29 는 2단계만
        r2 = r1 + [{"slot": "T2", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261111"}]
        self.assertEqual([x.slot for x in st.plan_orders(ctx_for(31, shares=22, rows=r2))], ["T3"])
        self.assertEqual(st.plan_orders(ctx_for(24, shares=22, rows=r2)), [])

    def test_no_second_buy_same_day(self):
        st = load_strategy("sso_vix", vc(0))
        self.assertEqual(st.plan_orders(ctx_for(31, existing=("T1",))), [])

    def test_each_tier_only_once(self):
        rows = [{"slot": "T1", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261110"}]
        self.assertEqual(cycle_tiers(rows, "20261111"), {1})
        st = load_strategy("sso_vix", vc(0))
        self.assertEqual([p.slot for p in st.plan_orders(ctx_for(26, shares=11, rows=rows))], ["T2"])       # T1 은 다시 안 삼
        self.assertEqual(st.plan_orders(ctx_for(22, shares=11, rows=rows)), [])                          # 20대 초반으로 내려와도 재매수 없음
        rows2 = rows + [{"slot": "T2", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261110"}]
        self.assertEqual(st.plan_orders(ctx_for(27, shares=22, rows=rows2)), [])                          # T1·T2 이미 삼, 30 미만이면 없음
        self.assertEqual([p.slot for p in st.plan_orders(ctx_for(31, shares=22, rows=rows2))], ["T3"])

    def test_cycle_resets_after_exit_fill(self):
        rows = [{"slot": "T1", "side": "BUY", "state": "FILLED", "filled_qty": 11, "trading_day": "20261101"},
                {"slot": "X", "side": "SELL", "state": "FILLED", "filled_qty": 11, "trading_day": "20261105"}]
        self.assertEqual(cycle_tiers(rows, "20261111"), set())
        st = load_strategy("sso_vix", vc(0))
        self.assertEqual([p.slot for p in st.plan_orders(ctx_for(21, shares=0, rows=rows))], ["T1"])

    def test_unfilled_old_buy_does_not_count(self):
        rows = [{"slot": "T1", "side": "BUY", "state": "CANCELLED", "filled_qty": 0, "trading_day": "20261110"}]
        self.assertEqual(cycle_tiers(rows, "20261111"), set())

    def test_exit_even_if_vix_only_just_below_15(self):
        rep = self.go(14.95, shares=22)
        o = {x["slot"]: x for x in rep["orders"]}
        self.assertEqual(list(o), ["X"])
        self.assertEqual((o["X"]["qty"], o["X"]["price"], o["X"]["type"]), (22, "58.18", "LIMIT"))          # bid 59.98 x 0.97
        self.assertEqual(self.go(15.0, shares=22)["orders"][0]["slot"], "X")                              # 15 정각도 청산
        self.assertEqual(self.go(15.01, shares=22)["orders"], [])                                         # 15 초과는 보유 유지

    def test_between_15_and_20_holds(self):
        self.assertEqual(self.go(17.5, shares=22)["orders"], [])

    def test_exit_when_flat_no_order(self):
        self.assertEqual(self.go(12)["orders"], [])

    def test_no_vix_no_order(self):
        rep = self.go(None)
        self.assertEqual(rep["orders"], [])
        self.assertEqual(rep["signals"][0]["signal"], "SSO_VIX_DATA_UNAVAILABLE")

    def test_only_in_window_before_close(self):
        for t in ((9, 40), (15, 10), (15, 55)):
            self.assertEqual(self.go(35, now=at(*t))["orders"], [], t)
        self.assertEqual([o["slot"] for o in self.go(35, now=at(15, 31))["orders"]], ["T3"])

    def test_early_close_day_window_shifts(self):
        class Early(FakeSession):
            def info(self, ny, first):
                r = super().info(ny, first); r["close"] = ny.replace(hour=13, minute=0); return r
        s = vc(0)
        io = VIO(21, qty=0, ask="60.00", last="60.00", cash="5000")
        rep = run_strategy(load_strategy("sso_vix", s), s, G, self.db, Early(), io, at(12, 35), live=False, transport=FakeTransport())
        self.assertEqual([o["slot"] for o in rep["orders"]], ["T1"])

    def test_live_sells_only_when_sell_enabled(self):
        s = vc(22); s["sell_enabled"] = False
        io = VIO(12, qty=22, ask="60.00", last="60.00", avg="60.00", cash="5000")
        tr = FakeTransport()
        rep = run_strategy(load_strategy("sso_vix", s), s, G, self.db, FakeSession(), io, at(15, 35), live=True, transport=tr, arm_token=ARM)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")

    def test_live_buy_sends_once_per_day(self):
        tr = FakeTransport()
        self.go(21, live=True, tr=tr)
        self.assertEqual([c["slot"] for c in tr.calls], ["T1"])
        self.go(21, live=True, tr=tr, now=at(15, 40))
        self.assertEqual(len(tr.calls), 1)

    def test_budget_below_one_share(self):
        rep = self.go(21, ask="900.00")
        self.assertEqual(rep["orders"][0]["status"], "SKIPPED_BUDGET_BELOW_ONE_SHARE")

    def test_bad_params(self):
        for bad in ({"tiers": [25, 20]}, {"tiers": []}, {"exit_vix": 22}, {"tiers": [20, True]}):
            with self.assertRaises(Blocked):
                self.go(21, **bad)

    def test_uses_broker_fx_when_holding(self):
        st = load_strategy("sso_vix", vc(0))
        self.assertEqual(st.plan_orders(ctx_for(21, shares=5, fx=Decimal("1300")))[0].qty, 12)            # 1,000,000 / 78,000 = 12.8


class Feed(unittest.TestCase):
    CBOE = "DATE,OPEN,HIGH,LOW,CLOSE\n11/09/2026,19,20,18,19.5\n11/10/2026,20,23,19,22.1\n"
    FRED = "DATE,VIXCLS\n2026-11-09,19.5\n2026-11-10,.\n"
    NOW = datetime(2026, 11, 30, 15, 35, tzinfo=NY)

    def cboe_json(self, t="2026-11-30T15:30:00", v=22.4):
        return json.dumps({"data": {"symbol": "_VIX", "current_price": v, "last_trade_time": t}, "timestamp": "x"})

    def yahoo_json(self, epoch, v=22.6):
        return json.dumps({"chart": {"result": [{"timestamp": [epoch - 60, epoch], "indicators": {"quote": [{"close": [22.0, v]}]}}]}})

    def test_parse_and_merge(self):
        c, f = vixfeed.parse_cboe(self.CBOE), vixfeed.parse_fred(self.FRED)
        self.assertEqual(c, [("2026-11-09", 19.5), ("2026-11-10", 22.1)])
        self.assertEqual(f, [("2026-11-09", 19.5)])
        self.assertEqual(vixfeed.merge(c, f)[-1], ("2026-11-10", 22.1))

    def test_quote_cboe_fresh(self):
        q = vixfeed.load_vix_now(self.NOW, 20, lambda url, timeout=40: self.cboe_json())
        self.assertEqual((q["value"], q["source"]), (22.4, "cboe"))

    def test_quote_falls_back_to_yahoo_when_cboe_fails_or_stale(self):
        epoch = int(datetime(2026, 11, 30, 15, 33, tzinfo=NY).timestamp())
        def f(url, timeout=40):
            if "cboe" in url:
                return self.cboe_json(t="2026-11-27T16:15:00")                   # 오래된 값
            return self.yahoo_json(epoch)
        q = vixfeed.load_vix_now(self.NOW, 20, f)
        self.assertEqual((q["value"], q["source"]), (22.6, "yahoo"))

    def test_quote_all_stale_or_failed_blocks(self):
        def bad(url, timeout=40):
            raise Blocked("x")
        with self.assertRaises(Blocked):
            vixfeed.load_vix_now(self.NOW, 20, bad)
        with self.assertRaises(Blocked):
            vixfeed.load_vix_now(self.NOW, 20, lambda url, timeout=40: self.cboe_json(t="2026-11-30T14:00:00"))

    def test_cache_fallback_and_fresh_skip(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.csv")
            calls = []
            def ok(url, timeout=40):
                calls.append(url); return self.CBOE if "cboe" in url else self.FRED
            self.assertEqual(vixfeed.load_vix(p, ok)[-1], ("2026-11-10", 22.1))
            n = len(calls)
            vixfeed.load_vix(p, ok, fresh_date="2026-11-10")
            self.assertEqual(len(calls), n)
            def bad(url, timeout=40):
                raise Blocked("x")
            self.assertEqual(vixfeed.load_vix(p, bad)[-1], ("2026-11-10", 22.1))
            with self.assertRaises(Blocked):
                vixfeed.load_vix(os.path.join(d, "none.csv"), bad)


if __name__ == "__main__":
    unittest.main()


class ExitVixStringTests(unittest.TestCase):
    def test_string_exit_vix_accepted(self):
        from qt.strategies import load_strategy
        from qt.core.common import Blocked
        base = {"symbol": "SSO", "params": {"tiers": [20, 25, 30]}}
        for raw, ok in (("15", True), (" 15 ", True), (15, True), ("abc", False), ("3", False), ("20", False)):
            st = load_strategy("sso_vix", {**base, "params": {"tiers": [20, 25, 30], "exit_vix": raw}})
            if ok:
                self.assertEqual(st.exit_vix(), 15.0)
            else:
                with self.assertRaises(Blocked):
                    st.exit_vix()
