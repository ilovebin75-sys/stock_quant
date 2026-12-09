"""[2026-12-08] 전량 청산(X)은 사이클(20거래일)당 1회. 청산 후에는 조건이 계속 맞아도 평소대로 A/B 매수를 이어간다.
bin spcx_qld 계열(qt/strategies/spcx_qld.py)과 K2 qld 계열(qt/k2/strategies/qld.py) 모두 확인한다."""
import unittest
from datetime import datetime, timedelta
from decimal import Decimal

from qt.core.common import NY
from qt.core.engine import exit_filled_before_today
from qt.core.types import Ctx
from qt.strategies import load_strategy
from qt.tests.test_core import Base, sc

DAY0 = datetime(2026, 8, 1)
UP = [(str((DAY0 + timedelta(days=i)).strftime("%Y%m%d")), Decimal(100 + i)) for i in range(100)]   # 상승추세: EMA20>EMA60


class DatedSession:
    """거래일(YYYYMMDD) -> 사이클 시작일 기준 거래일 수 n 을 돌려주는 가짜 세션."""
    def __init__(self, n_by_day):
        self.n_by_day = n_by_day

    def info(self, ny, first):
        return {"is_session": True, "n_sessions": self.n_by_day[ny.strftime("%Y%m%d")]}


def row(day, slot="X", side="SELL", filled=10):
    return {"side": side, "filled_qty": filled, "trading_day": day, "slot": slot}


class EngineHelper(unittest.TestCase):
    S = DatedSession({"20261109": 3, "20261110": 4, "20261111": 5, "20261001": 25})

    def f(self, rows, today="20261111", cycle_no=1):
        return exit_filled_before_today(rows, "2026-11-05", cycle_no, 20, self.S, today)

    def test_prior_day_fill_counts(self):
        self.assertTrue(self.f([row("20261110")]))

    def test_today_fill_does_not_count(self):
        self.assertFalse(self.f([row("20261111")]))

    def test_unfilled_or_other_slot_or_buy_does_not_count(self):
        self.assertFalse(self.f([row("20261110", filled=0)]))
        self.assertFalse(self.f([row("20261110", slot="S")]))
        self.assertFalse(self.f([row("20261110", side="BUY")]))

    def test_before_cycle_start_does_not_count(self):
        self.assertFalse(self.f([row("20261001")]))                           # 사이클 시작일(11/05) 이전

    def test_previous_cycle_does_not_count(self):
        s = DatedSession({"20261110": 25})                                   # 21번째 거래일 이후 = 2회차 사이클
        self.assertFalse(exit_filled_before_today([row("20261110")], "2026-11-05", 1, 20, s, "20261111"))
        self.assertTrue(exit_filled_before_today([row("20261110")], "2026-11-05", 2, 20, s, "20261111"))

    def test_partial_fill_counts(self):
        self.assertTrue(self.f([row("20261110", filled=1)]))


def mk(h, m, px, shares=40, done=False, slots=()):
    close = datetime(2026, 11, 30, 16, 0, tzinfo=NY)
    return Ctx(now_ny=datetime(2026, 11, 30, h, m, tzinfo=NY), session_open=close.replace(hour=9, minute=30),
               session_close=close, cycle_no=1, cycle_day=3, shares=shares, avg_cost=Decimal("150"),
               ask=Decimal(px), bid=Decimal(px), last_price=Decimal(px), existing_slots_today=set(slots),
               trend={"closes": UP}, ever_bought=True, exit_done_before_today=done)


class StrategyMixin:
    sid = None
    cfg = None
    LOW = "150"                                  # 현재가 < EMA20(약 190) -> 청산 조건 충족
    T = (15, 36)                                 # 청산 시간대(두 계열 모두 포함)

    def st(self, **params):
        c = dict(self.cfg)
        c["params"] = {**c.get("params", {}), **params}
        return load_strategy(self.sid, c)

    def slots(self, st, ctx):
        return [p.slot for p in st.plan_orders(ctx)]

    def test_first_exit_still_happens(self):
        st = self.st()
        c = mk(*self.T, self.LOW)
        self.assertTrue(st.wants_cancel_all(c))
        self.assertEqual([(p.slot, p.qty) for p in st.plan_orders(c)], [("X", 20)])                  # [2026-12-09] 청산은 보유의 50%

    def test_no_second_exit_in_same_cycle(self):
        st = self.st()
        c = mk(*self.T, self.LOW, done=True)
        self.assertFalse(st.wants_cancel_all(c))
        self.assertNotIn("X", self.slots(st, c))
        self.assertIn("A", self.slots(st, c))                                # 평소대로 A 매수 계속

    def test_flat_with_condition_true_buys_after_exit_in_same_cycle(self):
        st = self.st()
        c = mk(*self.T, self.LOW, shares=0, done=True)
        self.assertIn("A", self.slots(st, c))                                # 청산 후 보유 0: 조건이 맞아도 A 매수

    def test_b_continues_when_holding_again(self):
        st = self.st()
        c = mk(10, 0, self.LOW, done=True)                                   # 장 초반: B(평단-$1) 평소대로
        self.assertIn("B", self.slots(st, c))

    def test_new_cycle_exit_available_again(self):
        st = self.st()
        c = mk(*self.T, self.LOW, done=False)                                # 새 사이클: 아직 청산 이력 없음
        self.assertEqual([p.slot for p in st.plan_orders(c)], ["X"])

    def test_param_off_restores_repeat_exit(self):
        st = self.st(exit_once_per_cycle=False)
        c = mk(*self.T, self.LOW, done=True)
        self.assertEqual([p.slot for p in st.plan_orders(c)], ["X"])

    def test_exit_disabled_still_disabled(self):
        st = self.st(exit_enabled=False)
        c = mk(*self.T, self.LOW)
        self.assertFalse(st.wants_cancel_all(c))
        self.assertNotIn("X", self.slots(st, c))

    def test_signal_reports_exit_done(self):
        st = self.st()
        sigs = [s.get("signal") for s in st.sell_signals(mk(*self.T, self.LOW, done=True))]
        self.assertTrue(any("EXIT_DONE_THIS_CYCLE" in str(x) for x in sigs), sigs)
        sigs = [s.get("signal") for s in st.sell_signals(mk(*self.T, self.LOW, done=False))]
        self.assertFalse(any("EXIT_DONE_THIS_CYCLE" in str(x) for x in sigs), sigs)


class BinSpcxQld(StrategyMixin, unittest.TestCase):
    sid = "spcx_qld"
    cfg = {**sc(40), "symbol": "SPCX", "cycle_len": 20, "sell_enabled": True}


class BinTqqqQld(StrategyMixin, unittest.TestCase):
    sid = "tqqq_qld"
    cfg = {**sc(40), "symbol": "TQQQ", "cycle_len": 20, "sell_enabled": True}


class K2Qld(StrategyMixin, unittest.TestCase):
    sid = "qld"
    cfg = {**sc(40), "symbol": "QLD", "module": "k2.qld", "cycle_len": 20, "sell_enabled": True}


class K2TqqqQld(StrategyMixin, unittest.TestCase):
    sid = "tqqq_qld"
    cfg = {**sc(40), "symbol": "TQQQ", "module": "k2.tqqq_qld", "cycle_len": 20, "sell_enabled": True}


class BinSoxlQld(StrategyMixin, unittest.TestCase):
    """soxl_qld: 청산(X) 위에 손절(L)이 있다(서버 설정은 stop_loss_enabled=false). 손절이 꺼진 상태에서 청산 1회 규칙이 그대로 적용돼야 한다."""
    sid = "soxl_qld"
    cfg = {**sc(40, stop_loss_enabled=False), "symbol": "SOXL", "cycle_len": 20, "sell_enabled": True}


class BinAntQld(StrategyMixin, unittest.TestCase):
    sid = "ant_qld"
    cfg = {**sc(40), "symbol": "ANT", "cycle_len": 20, "sell_enabled": True}


class BinSpxlQld(StrategyMixin, unittest.TestCase):
    sid = "spxl_qld"
    cfg = {**sc(40), "symbol": "SPXL", "cycle_len": 20, "sell_enabled": True}


class BinNvdaQld(StrategyMixin, unittest.TestCase):
    sid = "nvda_qld"
    cfg = {**sc(40), "symbol": "NVDA", "cycle_len": 20, "sell_enabled": True}


class BinNvdaQldNew(StrategyMixin, unittest.TestCase):
    sid = "nvda_qld_new"
    # 이 전략은 'MACD 골든크로스일 때만 A/B 매수' 규칙이 따로 있다(청산 X·익절 S 는 MACD 와 무관). 여기서는 청산 규칙만 보려고 MACD 규칙을 끈다.
    cfg = {**sc(40, macd_gate=False), "symbol": "NVDA", "cycle_len": 20, "sell_enabled": True}


class K2Sso(StrategyMixin, unittest.TestCase):
    sid = "sso_qld"
    cfg = {**sc(40), "symbol": "SSO", "module": "k2.sso_qld", "cycle_len": 20, "sell_enabled": True}


class K2Upro(StrategyMixin, unittest.TestCase):
    sid = "upro_qld"
    cfg = {**sc(40), "symbol": "UPRO", "module": "k2.upro_qld", "cycle_len": 20, "sell_enabled": True}


class K2Googl(StrategyMixin, unittest.TestCase):
    sid = "googl_qld"
    cfg = {**sc(40), "symbol": "GOOGL", "module": "k2.googl_qld", "cycle_len": 20, "sell_enabled": True}


class K2Spcx(StrategyMixin, unittest.TestCase):
    sid = "spcx_qld"
    cfg = {**sc(40), "symbol": "SPCX", "module": "k2.spcx_qld", "cycle_len": 20, "sell_enabled": True}


class EngineWiring(Base):
    """run_strategy 전체 경로: 저널에 '어제 체결된 X' 가 있으면 오늘은 조건이 맞아도 청산하지 않고 A 를 낸다."""
    def setUp(self):
        super().setUp()
        from qt.tests.test_spcx_exit import SpcxExit
        self.helper = SpcxExit("seed")
        self.helper.db = self.db

    def seed_x(self, day, filled):
        from qt.core import journal
        from qt.core.types import OrderPlan
        journal.initialize(self.db)
        plan = OrderPlan("X", "SELL", 10, "LIMIT", Decimal("100"), "")
        k = journal.reserve(self.db, strategy_id="spcx_qld", symbol="SPCX", trading_day=day, plan=plan)
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000555", expect=("UNKNOWN",))
        if filled:
            journal.set_state(self.db, k, "FILLED", filled_qty=10, expect=("ACKED",))
            journal.set_meta(self.db, k, fill_price="100")
        else:
            journal.set_state(self.db, k, "CANCELLED", expect=("ACKED",))

    def run_it(self, qty=10):
        from qt.tests.test_spcx_exit import TIO, CTransport
        io = TIO(UP, qty=qty, ask="45.00", last="45.00", avg="120.00", open_orders=0, rows=[], cash="5000")
        return self.helper.go(io, CTransport(io), cfg=self.helper.cfg(cycle_start_date="2026-11-05"), live=False)   # 사이클 시작일 고정(테스트 저널에는 매수 기록이 없음)

    def slots(self, rep):
        return [o.get("slot") for o in rep["orders"] if o.get("slot")]

    def test_prior_filled_exit_blocks_repeat_exit(self):
        self.seed_x("20261110", True)                                          # 어제 전량 청산 체결 -> 보유 0
        sl = self.slots(self.run_it(qty=0))
        self.assertNotIn("X", sl)
        self.assertIn("A", sl)

    def test_prior_unfilled_exit_does_not_block(self):
        self.seed_x("20261110", False)                                         # 어제 청산 주문이 체결 없이 취소됨 -> 아직 보유 10주
        self.assertIn("X", self.slots(self.run_it()))

    def test_no_prior_exit_exits(self):
        self.assertIn("X", self.slots(self.run_it()))


if __name__ == "__main__":
    unittest.main()


class ExitSellRatio(unittest.TestCase):
    """[2026-12-09] 청산(X)은 보유의 exit_sell_ratio(기본 0.5) 만 내림 매도, 최소 1주, 비율 1 이면 전량."""

    def _qty(self, mod, shares, **params):
        from decimal import Decimal
        st = mod.Strategy.__new__(mod.Strategy)
        st.params = dict(params)
        st._p = lambda k, d=None, _p=st.params: _p.get(k, d)
        return st._exit_qty(shares)

    def test_all_variants(self):
        from qt.strategies import spcx_qld as b
        from qt.k2.strategies import qld as k
        for mod in (b, k):
            self.assertEqual(self._qty(mod, 40), 20)
            self.assertEqual(self._qty(mod, 7), 3)                       # 내림
            self.assertEqual(self._qty(mod, 1), 1)                       # 1주는 그대로 1주(전량)
            self.assertEqual(self._qty(mod, 2), 1)
            self.assertEqual(self._qty(mod, 40, exit_sell_ratio="1"), 40)
            self.assertEqual(self._qty(mod, 10, exit_sell_ratio="0.3"), 3)
            from qt.core.common import Blocked
            for bad in ("0", "1.5", "-1"):
                with self.assertRaises(Blocked):
                    self._qty(mod, 10, exit_sell_ratio=bad)
