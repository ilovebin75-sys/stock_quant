"""[2026-12-10] bin tqqq_qld 부분 매도 P1/P2/P3 (params.ema_sell_enabled, 기본 꺼짐)."""
import unittest
from decimal import Decimal

from qt.core.engine import sold_slots_in_cycle, filled_sells_in_cycle
from qt.core.indicators import compute_trend
from qt.strategies import load_strategy
from qt.strategies.schd import ema_series
from qt.tests.test_core import sc
sc_ = sc
from qt.tests.test_exit_once_per_cycle import UP, DatedSession, mk, row

BASE = [c for _, c in UP]
E = {n: float(ema_series(BASE, n)[-1]) for n in (5, 10, 20)}


def D(x):
    return Decimal(str(round(float(x), 2)))


class Tiers(unittest.TestCase):
    cfg = {**sc(10), "symbol": "TQQQ", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("tqqq_qld", c)

    def ctx(self, op, px, shares=40, sold=(), slots=(), done=False, hm=(15, 36)):
        c = mk(*hm, str(px), shares=shares, done=done, slots=slots)
        c.trend = {"closes": UP, "today_open": None if op is None else D(op)}
        c.cycle_sold_slots = set(sold)
        return c

    def plan(self, st, c):
        return [(p.slot, p.side, p.qty) for p in st.plan_orders(c)]

    def test_default_off(self):
        c = self.ctx(E[5] + 1, E[5] - 1)
        st = self.st(on=False)
        self.assertFalse(st.wants_cancel_all(c))
        self.assertNotIn("P1", [p.slot for p in st.plan_orders(c)])
        self.assertIn("A", [p.slot for p in st.plan_orders(c)])

    def test_p1(self):
        st, c = self.st(), self.ctx(E[5] + 1, E[5] - 1)
        self.assertTrue(st.wants_cancel_all(c))
        self.assertEqual(self.plan(st, c), [("P1", "SELL", 4)])                 # 40주의 10%

    def test_p1_not_triggered_when_price_above_ema5(self):
        st, c = self.st(), self.ctx(E[5] + 1, E[5] + 0.5)
        self.assertFalse(st.wants_cancel_all(c))
        self.assertIn("A", [p.slot for p in st.plan_orders(c)])

    def test_p2(self):
        st, c = self.st(), self.ctx((E[5] + E[10]) / 2, E[10] - 0.5)
        self.assertEqual(self.plan(st, c), [("P2", "SELL", 8)])                 # 20%

    def test_p3_only_after_exit_done_else_x_first(self):
        st = self.st()
        op, px = (E[10] + E[20]) / 2, E[20] - 0.5
        c = self.ctx(op, px)
        self.assertEqual([s for s, _, _ in self.plan(st, c)], ["X"])            # 청산 조건도 맞으면 X 우선
        c = self.ctx(op, px, done=True)
        self.assertEqual(self.plan(st, c), [("P3", "SELL", 8)])

    def test_once_per_cycle(self):
        st = self.st()
        c = self.ctx(E[5] + 1, E[5] - 1, sold=("P1",))
        self.assertFalse(st.wants_cancel_all(c))
        self.assertNotIn("P1", [p.slot for p in st.plan_orders(c)])

    def test_other_tier_still_available_after_p1(self):
        st = self.st()
        c = self.ctx((E[5] + E[10]) / 2, E[10] - 0.5, sold=("P1",))
        self.assertEqual(self.plan(st, c)[0][0], "P2")

    def test_same_day_order_exists_no_second_order_and_no_A(self):
        st = self.st()
        c = self.ctx(E[5] + 1, E[5] - 1, slots=("P1",))
        self.assertFalse(st.wants_cancel_all(c))
        self.assertEqual(st.plan_orders(c), [])

    def test_open_unavailable_no_order(self):
        st, c = self.st(), self.ctx(None, E[5] - 1)
        self.assertFalse(st.wants_cancel_all(c))
        self.assertTrue(any(s["signal"] == "P_OPEN_UNAVAILABLE" for s in st.sell_signals(c)))
        self.assertNotIn("P1", [p.slot for p in st.plan_orders(c)])

    def test_open_below_ema20_no_tier(self):
        st, c = self.st(), self.ctx(E[20] - 1, E[5] - 1, done=True)
        self.assertEqual([s for s, _, _ in self.plan(st, c) if s.startswith("P")], [])

    def test_outside_window_nothing(self):
        st, c = self.st(), self.ctx(E[5] + 1, E[5] - 1, hm=(11, 0))
        self.assertFalse(st.wants_cancel_all(c))

    def test_small_holding_min_one_share(self):
        st, c = self.st(), self.ctx(E[5] + 1, E[5] - 1, shares=5)
        self.assertEqual(self.plan(st, c), [("P1", "SELL", 1)])

    def test_custom_fraction(self):
        st, c = self.st(ema_sell_p1_frac="0.25"), self.ctx(E[5] + 1, E[5] - 1)
        self.assertEqual(self.plan(st, c), [("P1", "SELL", 10)])

    def test_sell_price_is_bid_x_097(self):
        st, c = self.st(), self.ctx(E[5] + 1, E[5] - 1)
        p = st.plan_orders(c)[0]
        self.assertEqual(p.price, (c.bid * Decimal("0.97")).quantize(Decimal("0.01")))

    def test_inherited_strategies_stay_off(self):
        for name in ("soxl_qld",):
            c = dict(self.cfg); c["params"] = {}
            st = load_strategy(name, c)
            self.assertFalse(st._ema_sell_on())


class K2Tiers(Tiers):
    """K2 tqqq_qld (qt/k2/strategies/tqqq_qld.py) 도 같은 규칙. 판정 시간창은 청산(X)과 같은 폐장 25분 전~10분 전."""
    cfg = {**sc(10), "symbol": "TQQQ", "module": "k2.tqqq_qld", "cycle_len": 20, "sell_enabled": True}

    def test_inherited_strategies_stay_off(self):
        st = self.st(on=False)
        self.assertFalse(st._ema_sell_on())

    def test_window_is_25_to_10_before_close(self):
        st = self.st()
        self.assertTrue(st.wants_cancel_all(self.ctx(E[5] + 1, E[5] - 1, hm=(15, 36))))     # 폐장 24분 전: 안
        self.assertFalse(st.wants_cancel_all(self.ctx(E[5] + 1, E[5] - 1, hm=(15, 20))))    # 폐장 40분 전: 밖
        self.assertFalse(st.wants_cancel_all(self.ctx(E[5] + 1, E[5] - 1, hm=(15, 55))))    # 폐장 5분 전: 밖


class K2QldTiers(K2Tiers):
    """K2 qld (qt/k2/strategies/qld.py, QLD 종목) 도 같은 규칙."""
    cfg = {**sc(10), "symbol": "QLD", "module": "k2.qld", "cycle_len": 20, "sell_enabled": True}

    def test_signal_prefix(self):
        st = self.st()
        sigs = [x["signal"] for x in st.sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("QLD_P_TRIGGERED", sigs)


class SpcxTiers(Tiers):
    """bin spcx_qld (qt/strategies/spcx_qld.py) 도 같은 규칙."""
    cfg = {**sc(10), "symbol": "SPCX", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("spcx_qld", c)

    def test_signal_prefix_by_symbol(self):
        st = self.st()
        sigs = [x["signal"] for x in st.sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("SPCX_P_TRIGGERED", sigs)


class AntTiers(Tiers):
    """bin ant_qld 도 같은 규칙 (tqqq_qld 를 물려받음)."""
    cfg = {**sc(10), "symbol": "ANT", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("ant_qld", c)

    def test_signal_prefix_by_symbol(self):
        sigs = [x["signal"] for x in self.st().sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("ANT_P_TRIGGERED", sigs)


class QldNewTiers(Tiers):
    """bin qld (module qld_new) — tqqq_qld 와 같은 규칙, 종목 QLD."""
    cfg = {**sc(10), "symbol": "QLD", "module": "qld_new", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("qld", c)

    def test_signal_prefix_by_symbol(self):
        sigs = [x["signal"] for x in self.st().sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("QLD_P_TRIGGERED", sigs)


class UsdQldTiers(Tiers):
    """bin usd_qld — tqqq_qld 와 같은 규칙, 종목 USD."""
    cfg = {**sc(10), "symbol": "USD", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("usd_qld", c)

    def test_signal_prefix_by_symbol(self):
        sigs = [x["signal"] for x in self.st().sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("USD_P_TRIGGERED", sigs)


class ExitSignalName(Tiers):
    """청산 신호 이름은 종목 이름으로 (예전에는 모든 전략이 SPCX_EXIT_* 로 찍혔음)."""
    def test_exit_signal_uses_symbol(self):
        for name, sym in (("tqqq_qld", "TQQQ"), ("usd_qld", "USD"), ("qld", "QLD")):
            c = dict(self.cfg); c["symbol"] = sym; c["params"] = {}
            if name == "qld": c["module"] = "qld_new"
            st = load_strategy(name, c)
            sigs = [x["signal"] for x in st.sell_signals(self.ctx(E[20] + 1, E[20] + 1))]
            self.assertIn(f"{sym}_EXIT_NOT_TRIGGERED", sigs)
            self.assertFalse([x for x in sigs if x.startswith("SPCX_")], sigs)


class TsllQldTiers(Tiers):
    """bin tsll_qld — qld 와 같은 규칙, 종목 TSLL."""
    cfg = {**sc(10), "symbol": "TSLL", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("tsll_qld", c)

    def test_signal_prefix_by_symbol(self):
        sigs = [x["signal"] for x in self.st().sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("TSLL_P_TRIGGERED", sigs)


class SpchQldTiers(Tiers):
    """bin spch_qld — qld 와 같은 규칙, 종목 SPCH."""
    cfg = {**sc(10), "symbol": "SPCH", "cycle_len": 20, "sell_enabled": True}

    def st(self, on=True, **params):
        c = dict(self.cfg)
        c["params"] = {"ema_sell_enabled": on, **params}
        return load_strategy("spch_qld", c)

    def test_signal_prefix_by_symbol(self):
        sigs = [x["signal"] for x in self.st().sell_signals(self.ctx(E[5] + 1, E[5] - 1))]
        self.assertIn("SPCH_P_TRIGGERED", sigs)


class K2SpcxTiers(K2Tiers):
    """K2 spcx_qld (qld 를 물려받음) 도 같은 규칙."""
    cfg = {**sc(10), "symbol": "SPCX", "module": "k2.spcx_qld", "cycle_len": 20, "sell_enabled": True}


class EngineHelpers(unittest.TestCase):
    S = DatedSession({"20261110": 4, "20261111": 5})

    def test_sold_slots_and_tp_not_blocked(self):
        rows = [row("20261110", slot="P1"), row("20261111", slot="S")]
        self.assertEqual(sold_slots_in_cycle(rows, "2026-11-05", 1, 20, self.S), {"P1", "S"})
        self.assertEqual(filled_sells_in_cycle([row("20261110", slot="P1")], "2026-11-05", 1, 20, self.S), 0)   # P 는 익절 1회에 안 세짐
        self.assertEqual(filled_sells_in_cycle(rows, "2026-11-05", 1, 20, self.S), 1)

    def test_unfilled_not_counted(self):
        self.assertEqual(sold_slots_in_cycle([row("20261110", slot="P1", filled=0)], "2026-11-05", 1, 20, self.S), set())


class TodayOpen(unittest.TestCase):
    def rows(self, with_today, open_pric="190.5"):
        from datetime import date, timedelta
        out = []
        for i in range(100):
            d = date(2026, 8, 1) + timedelta(days=i)
            out.append({"dt": d.strftime("%Y%m%d"), "cur_prc": str(100 + i), "open_pric": str(99 + i), "high_pric": str(101 + i), "low_pric": str(98 + i)})
        if with_today:
            out.append({"dt": "20261109", "cur_prc": "200", "open_pric": open_pric, "high_pric": "201", "low_pric": "190"})
        return out

    def test_today_open_parsed_and_not_in_closes(self):
        from datetime import date
        t = compute_trend(self.rows(True), date(2026, 11, 9))
        self.assertEqual(t["today_open"], Decimal("190.5"))
        self.assertTrue(all(d < "20261109" for d, _ in t["closes"]))

    def test_missing_today_row_or_open(self):
        from datetime import date
        self.assertIsNone(compute_trend(self.rows(False), date(2026, 11, 9))["today_open"])
        self.assertIsNone(compute_trend(self.rows(True, open_pric="0"), date(2026, 11, 9))["today_open"])


if __name__ == "__main__":
    unittest.main()


class DashboardBacktest(unittest.TestCase):
    """대시보드 백테스트 시뮬레이터가 오늘 시가·사이클 매도 기록을 전략에 넘겨 매도 1·2·3 이 반영되는지."""

    def bars(self):
        from datetime import date, timedelta
        out = []
        for i in range(101):
            d = date(2026, 8, 1) + timedelta(days=i)
            c = Decimal(100 + i)
            out.append({"d": d, "o": c - 1, "h": c + 1, "l": c - 2, "c": c})
        last = out[-1]                                                   # 마지막 날: 시가 > EMA5, 종가 < EMA5 (EMA20 위)
        last.update(o=Decimal("205"), h=Decimal("206"), l=Decimal("194"), c=Decimal("195"))
        return out

    MODULE = None

    def sim(self, on):
        from qt.bt import bt_dashboard as b
        sc = {**sc_(), "symbol": "TQQQ", "cycle_len": 20, "params": {"ema_sell_enabled": on}}
        if self.MODULE:
            sc["module"] = self.MODULE
        st = load_strategy("tqqq_qld", sc)
        bars = self.bars()
        return b.simulate(st, sc, bars, bars[-1]["d"], bars[-1]["d"], key="t_psell", init_shares=40)

    def test_psell_reflected_when_on(self):
        r = self.sim(True)
        self.assertEqual(r["counts"]["psell"], 1)
        self.assertEqual(r["end_shares"], 36)

    def test_off_no_psell(self):
        r = self.sim(False)
        self.assertEqual(r["counts"]["psell"], 0)
        self.assertEqual(r["end_shares"], 40)


class K2DashboardBacktest(DashboardBacktest):
    MODULE = "k2.tqqq_qld"


class K2QldDashboardBacktest(DashboardBacktest):
    MODULE = "k2.qld"
