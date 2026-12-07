"""공통 코어 + QQQM 전략 테스트. 가짜 브로커/세션/전송만 사용 (네트워크·실계좌 없음)."""
import json
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from qt.core import journal
from qt.core.common import Blocked, cycle_position
from qt.core.engine import ledger_position, reconcile, run_strategy
from qt.core.safety import arm_ok, validate_config
from qt.core.transport import CliTransport
from qt.core.types import OrderPlan, Snapshot
from qt.strategies import load_strategy
from qt.strategies.base import BaseStrategy
from qt.strategies.qqqm import sell_qty

NY = ZoneInfo("America/New_York")
DAY = "20261111"
ARM = "I_ACCEPT_REAL_ORDERS_" + DAY
G = {"close_buffer_min": 5, "max_buy_premium": "1.15"}


def at(h, m, day=11):
    return datetime(2026, 11, day, h, m, tzinfo=NY)


def sc(shares=1, **params):
    return {"enabled": True, "symbol": "QQQM", "exchange": "NASDAQ",
            "max_order_notional_usd": "400", "history_start": "20261105",
            "initial_position": {"shares": shares, "avg_cost": "276.73"}, "params": params}


def qqqm(shares=1, **params):
    return load_strategy("qqqm", sc(shares, **params))


class FakeSession:
    def __init__(self, n=2, session=True):
        self.n, self.session, self.starts = n, session, []                  # n=2: 사이클 2회차(A+B 가 나가는 날)

    def info(self, ny, first):
        self.starts.append(first)
        if not self.session:
            return {"is_session": False, "n_sessions": 0}
        return {"is_session": True, "n_sessions": self.n,
                "open": ny.replace(hour=9, minute=30, second=0, microsecond=0),
                "close": ny.replace(hour=16, minute=0, second=0, microsecond=0)}


class FakeIO:
    def __init__(self, qty=1, cash="1000", ask="282.40", open_orders=0, rows=None, date=DAY, last="283.10", avg=None, sellable=None):
        self.qty, self.cash, self.ask, self.open_orders, self.rows, self.date, self.last, self.avg = \
            qty, cash, ask, open_orders, rows or [], date, last, avg
        self.sellable = sellable

    def snapshot(self, strategy, sc_):
        a = Decimal(self.ask)
        return Snapshot(self.qty, self.qty if self.sellable is None else self.sellable,
                        None if self.avg is None else Decimal(self.avg), self.open_orders, Decimal(self.cash), a, a - Decimal("0.02"),
                        self.date, self.date, Decimal(self.last))

    def orders(self, strategy):
        return self.rows


class FakeTransport:
    def __init__(self, response=None, exc=None, verified=True):
        self.calls, self.response, self.exc, self.verified = [], response, exc, verified

    def build(self, strategy, plan, live=True):
        if not self.verified:
            raise Blocked("ORDER_CLI_SPEC_NOT_VERIFIED_BY_USER")
        return {"symbol": strategy.symbol, "slot": plan.slot, "price": str(plan.price), "type": plan.order_type}

    def send(self, req):
        self.calls.append(req)
        if self.exc:
            raise self.exc
        if self.response is not None:
            return self.response
        return {"return_code": 0, "ord_no": "0000990%02d" % len(self.calls)}


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = Path(self._td.name) / "j.sqlite3"

    def tearDown(self):
        self._td.cleanup()

    def run_(self, st=None, io=None, now=None, tr=None, live=True, arm=ARM, session=None, sc_=None, g=None):
        st = st or qqqm()
        return run_strategy(st, sc_ or sc(), g or G, self.db, session or FakeSession(), io or FakeIO(),
                            now or at(15, 35), live=live, transport=tr, arm_token=arm if live else None)


class CoreTests(Base):
    def test_dry_run_never_sends(self):
        tr = FakeTransport()
        rep = self.run_(tr=tr, live=False)
        self.assertEqual((rep["broker_orders_sent"], tr.calls), (0, []))
        a = [o for o in rep["orders"] if o["slot"] == "A"][0]
        self.assertEqual((a["status"], a["price"]), ("DRY_RUN_NOT_SENT", "310.64"))
        self.assertEqual(journal.intents(self.db), [])

    def test_unverified_blocks(self):
        rep = self.run_(tr=FakeTransport(verified=False), live=False)
        self.assertTrue(all(o["status"].startswith("BLOCKED_ORDER_CLI_SPEC") for o in rep["orders"]))

    def test_live_requires_arm(self):
        for bad in (None, "I_ACCEPT_REAL_ORDERS_20261110", "yes"):
            with self.assertRaises(Blocked):
                self.run_(tr=FakeTransport(), arm=bad)

    def test_market_closed(self):
        self.assertEqual(self.run_(live=False, session=FakeSession(session=False))["status"], "NO_ACTION")

    def test_single_send_then_duplicate_blocked(self):
        tr = FakeTransport()
        rep = self.run_(tr=tr)
        self.assertEqual({o["slot"] for o in rep["orders"] if o["status"] == "ACKED"}, {"A", "B"})
        self.assertEqual(len(tr.calls), 2)
        rep2 = self.run_(tr=tr, io=FakeIO(open_orders=2), now=at(15, 36))
        self.assertEqual((len(tr.calls), rep2["orders"]), (2, []))

    def test_exception_leaves_unknown_and_blocks_after(self):
        tr = FakeTransport(exc=TimeoutError("x"))
        rep = self.run_(tr=tr)
        self.assertEqual((rep["status"], len(tr.calls)), ("BLOCKED", 1))
        tr2 = FakeTransport()
        rep2 = self.run_(tr=tr2, now=at(15, 40))
        self.assertEqual(rep2["status"], "BLOCKED")
        self.assertIn("UNRESOLVED_INTENT", rep2["reason"])
        self.assertEqual(tr2.calls, [])

    def test_reject_not_retried(self):
        tr = FakeTransport(response={"return_code": 1234})
        rep = self.run_(tr=tr)
        self.assertEqual(rep["orders"][0]["status"], "REJECTED")
        self.run_(tr=tr, now=at(15, 40))
        self.assertEqual(len(tr.calls), 2)

    def test_duplicate_ord_no_not_trusted(self):
        tr = FakeTransport(response={"return_code": 0, "ord_no": "000055555"})
        rep = self.run_(tr=tr)
        self.assertEqual((rep["status"], len(tr.calls)), ("BLOCKED", 2))

    def test_accepted_without_ord_no_unknown(self):
        tr = FakeTransport(response={"return_code": 0})
        rep = self.run_(tr=tr)
        self.assertEqual((rep["status"], len(tr.calls)), ("BLOCKED", 1))

    def test_preflight_blocks(self):
        for io, frag in ((FakeIO(qty=2), "QTY_MISMATCH"), (FakeIO(date="20261110"), "NOT_CURRENT")):
            tr = FakeTransport()
            rep = self.run_(tr=tr, io=io)
            self.assertEqual(rep["status"], "BLOCKED")
            self.assertIn(frag, rep["reason"])
            self.assertEqual(tr.calls, [])

    def test_cash_cap_and_premium(self):
        tr = FakeTransport()
        rep = self.run_(tr=tr, io=FakeIO(cash="100"))
        self.assertTrue(all(o["status"] == "SKIPPED_INSUFFICIENT_ORDERABLE_CASH" for o in rep["orders"]))
        rep = self.run_(tr=tr, sc_={**sc(), "max_order_notional_usd": "300"}, live=False)
        self.assertIn("SKIPPED_OVER_NOTIONAL_CAP", [o["status"] for o in rep["orders"]])   # A 310.64 > 300
        self.assertEqual(tr.calls, [])

    def test_windows_and_close_buffer(self):
        for t in (at(15, 29), at(15, 51)):
            rep = self.run_(tr=FakeTransport(), now=t, live=False)
            self.assertNotIn("A", [o["slot"] for o in rep["orders"]])
        rep = self.run_(st=qqqm(a_end_ny="16:00"), tr=FakeTransport(), now=at(15, 57), live=False)
        self.assertEqual(rep["orders"], [])

    def test_fill_reconcile_updates_ledger(self):
        tr = FakeTransport()
        self.run_(tr=tr)
        a = [i for i in journal.intents(self.db) if i["slot"] == "A"][0]
        rows = [{"ord_dt": DAY, "ord_no": a["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매수",
                 "ord_qty": "1", "cntr_qty": "1", "ord_remnq": "0", "cntr_uv": "283.10"}]
        rep = self.run_(tr=tr, io=FakeIO(qty=2, open_orders=1, rows=rows), now=at(15, 45))
        self.assertEqual(rep["status"], "OK", rep)
        pos = ledger_position(qqqm(), journal.intents(self.db, "qqqm"))
        self.assertEqual(pos["shares"], 2)
        self.assertEqual(pos["avg_cost"], ((Decimal("276.73") + Decimal("283.10")) / 2).quantize(Decimal("0.01")))

    def test_unknown_link_only_when_single_candidate(self):
        self.run_(tr=FakeTransport(exc=TimeoutError("x")))
        row = lambda n: {"ord_dt": DAY, "ord_no": n, "stk_cd": "QQQM", "slby_tp_nm": "매수", "ord_qty": "1",
                         "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"}
        reconcile(self.db, FakeIO(rows=[row("000070001"), row("000070002")]), qqqm(), sc(), at(15, 40))
        self.assertIn("UNKNOWN", [i["state"] for i in journal.intents(self.db)])
        reconcile(self.db, FakeIO(rows=[row("000077777")]), qqqm(), sc(), at(15, 40))
        st = [i for i in journal.intents(self.db) if i["broker_order_no"] == "000077777"]
        self.assertEqual(st[0]["state"], "ACKED")

    def test_claim_atomic(self):
        journal.initialize(self.db)
        key = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day=DAY,
                              plan=OrderPlan("A", "BUY", 1, "LOC", Decimal("1")))
        self.assertEqual((journal.claim_send(self.db, key), journal.claim_send(self.db, key)), (True, False))

    def test_prior_day_unfilled_cleared(self):
        self.run_(tr=FakeTransport(), now=at(10, 0))                       # B 만 제출
        b = [i for i in journal.intents(self.db) if i["slot"] == "B"][0]
        row = {"ord_dt": DAY, "ord_no": b["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매수", "ord_qty": "1",
               "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"}
        rep = self.run_(live=False, io=FakeIO(date="20261112", rows=[row]), now=at(10, 0, 12), session=FakeSession(2))
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual([i["state"] for i in journal.intents(self.db) if i["slot"] == "B"][0], "CANCELLED")

    def test_arm_tokens_and_cycle(self):
        n = at(10, 0)
        self.assertTrue(arm_ok("I_ACCEPT_REAL_ORDERS_20261111", n))
        self.assertTrue(arm_ok("I_ACCEPT_REAL_ORDERS_UNTIL_20261212", n))
        for bad in ("I_ACCEPT_REAL_ORDERS_20261110", "I_ACCEPT_REAL_ORDERS_UNTIL_20261213",
                    "I_ACCEPT_REAL_ORDERS_UNTIL_20261110", "I_ACCEPT_REAL_ORDERS_20269999", None):
            self.assertFalse(arm_ok(bad, n))
        self.assertEqual([cycle_position(x) for x in (1, 40, 41, 80, 81)], [(1, 1), (1, 40), (2, 1), (2, 40), (3, 1)])


class QqqmRuleTests(Base):
    def test_prices_match_original(self):
        rep = self.run_(st=qqqm(5), sc_=sc(5), io=FakeIO(qty=5), tr=FakeTransport(), live=False)
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}, {"A": "310.64", "B": "275.73", "S": "345.91"})
    def test_zero_shares_plans_a_only(self):
        rep = self.run_(st=qqqm(0), io=FakeIO(qty=0), tr=FakeTransport(), live=False, sc_=sc(0))
        self.assertEqual([o["slot"] for o in rep["orders"]], ["A"])

    def test_tp_quantity_is_20_percent_of_holdings_and_none_below_5_shares(self):
        f = Decimal("0.20")
        self.assertEqual([sell_qty(n, f) for n in (1, 2, 3, 4)], [0, 0, 0, 0])                    # 20% 내림이 0주 -> 매도 없음
        self.assertEqual([sell_qty(n, f) for n in (5, 9, 10, 14, 25, 803)], [1, 1, 2, 2, 5, 160])  # 내림
        self.assertEqual(sell_qty(1, Decimal("1")), 1)
    def test_tp_fraction_setting_validated_and_legacy_key_ignored(self):
        from qt.core.types import Ctx
        n = at(9, 31)
        ctx = Ctx(now_ny=n, session_open=n, session_close=n, cycle_no=1, cycle_day=2, shares=50, avg_cost=Decimal("100"),
                  ask=Decimal("100"), bid=Decimal("100"), last_price=Decimal("100"))
        sell = lambda st: [p for p in st.plan_orders(ctx) if p.slot == "S"][0]
        self.assertEqual(sell(qqqm(50)).qty, 10)                                                  # 기본 20%
        ctx4 = Ctx(now_ny=n, session_open=n, session_close=n, cycle_no=1, cycle_day=2, shares=4, avg_cost=Decimal("100"),
                   ask=Decimal("100"), bid=Decimal("100"), last_price=Decimal("100"))
        self.assertEqual([p for p in qqqm(4).plan_orders(ctx4) if p.slot == "S"], [])             # 4주: 20% 내림 0주 -> S 없음
        self.assertEqual(sell(qqqm(50, tp_sell_fraction="0.30")).qty, 15)
        self.assertEqual(sell(qqqm(50, tp_fraction="0.90")).qty, 10)                              # 예전 키는 무시
        for bad in ("20", "0", "-0.1", "1.5", "abc", True):
            with self.assertRaises(Blocked):
                qqqm(50, tp_sell_fraction=bad).plan_orders(ctx)
    def test_no_day40_sell(self):
        rep = self.run_(st=qqqm(5), sc_=sc(5), io=FakeIO(qty=5), tr=FakeTransport(), live=False,
                        session=FakeSession(40), now=at(10, 0))
        self.assertEqual([o["slot"] for o in rep["orders"] if o["slot"] == "S"], ["S"])          # 40일차에도 S 는 평소와 같은 익절 지정가뿐
        self.assertEqual(rep["preflight"]["cycle_day"], 40)
        self.assertEqual(rep["signals"], [])


class SellOrderTests(Base):
    def sell_sc(self, shares=5, **kw):
        return {**sc(shares), "sell_enabled": True, **kw}                          # 익절은 보유 5주 이상(20% 내림 >= 1주)일 때만

    def test_daily_limit_sell_at_open_price_and_window(self):
        five = dict(st=qqqm(5), sc_=sc(5), io=FakeIO(qty=5))
        rep = self.run_(tr=FakeTransport(), live=False, now=at(9, 31), **five)
        s = [o for o in rep["orders"] if o["slot"] == "S"][0]
        self.assertEqual((s["status"], s["price"], s["qty"], s["type"]), ("DRY_RUN_NOT_SENT", "345.91", 1, "LIMIT"))
        self.assertNotIn("B", [o["slot"] for o in rep["orders"]])                # B 는 09:45 이후
        early = self.run_(tr=FakeTransport(), live=False, now=at(9, 29), **five)
        self.assertEqual([o for o in early["orders"] if o["slot"] == "S"], [])   # 09:30 전에는 없음
        four = self.run_(tr=FakeTransport(), live=False, now=at(9, 32), st=qqqm(4), sc_=sc(4), io=FakeIO(qty=4))
        self.assertEqual([o for o in four["orders"] if o["slot"] == "S"], [])    # 4주: 20% 내림이 0주라 익절 없음
    def test_no_sell_when_flat(self):
        rep = self.run_(st=qqqm(0), sc_=sc(0), io=FakeIO(qty=0), tr=FakeTransport(), live=False, now=at(9, 31))
        self.assertEqual([o for o in rep["orders"] if o["slot"] == "S"], [])

    def test_live_sell_disabled_in_config_is_signal_only(self):
        tr = FakeTransport()
        rep = self.run_(st=qqqm(5), sc_=sc(5), io=FakeIO(qty=5), tr=tr, now=at(9, 31))
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep["signals"][0]["transmit"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")
    def test_live_sell_sent_once_and_recorded(self):
        tr = FakeTransport()
        rep = self.run_(st=qqqm(5), io=FakeIO(qty=5), tr=tr, now=at(9, 31), sc_=self.sell_sc())
        self.assertEqual([o["status"] for o in rep["orders"]], ["ACKED"])
        self.assertEqual([c["slot"] for c in tr.calls], ["S"])
        row = journal.intents(self.db)[0]
        self.assertEqual((row["side"], row["slot"], row["qty"], row["limit_price"]), ("SELL", "S", 1, "345.91"))
        # 같은 날 재실행: 추가 주문 없음 (실계좌처럼 접수된 매도 1주가 매도가능수량을 5 -> 4 로 묶음)
        rep2 = self.run_(st=qqqm(5), io=FakeIO(qty=5, open_orders=1, sellable=4), tr=tr, now=at(9, 36), sc_=self.sell_sc())
        self.assertEqual((rep2["status"], len(tr.calls)), ("OK", 1))
    def test_sell_qty_limits(self):
        from qt.core.safety import check_plan
        snap = FakeIO(qty=2).snapshot(qqqm(), sc())
        mk = lambda q: OrderPlan("S", "SELL", q, "LIMIT", Decimal("345.91"))
        self.assertIsNone(check_plan(mk(2), snap, Decimal("0"), sc(), G, 2))
        self.assertEqual(check_plan(mk(3), snap, Decimal("0"), sc(), G, 2), "SKIPPED_SELL_QTY_EXCEEDS_HOLDINGS")
        self.assertEqual(check_plan(mk(2), snap, Decimal("0"), sc(), G, 1), "SKIPPED_SELL_QTY_EXCEEDS_HOLDINGS")

    def test_sell_fill_reduces_ledger_keeps_average(self):
        tr = FakeTransport()
        self.run_(st=qqqm(5), io=FakeIO(qty=5), tr=tr, now=at(9, 31), sc_=self.sell_sc())
        s = journal.intents(self.db)[0]
        row = {"ord_dt": DAY, "ord_no": s["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매도",
               "ord_qty": "1", "cntr_qty": "1", "ord_remnq": "0", "cntr_uv": "346.00"}
        rep = self.run_(st=qqqm(5), live=False, tr=FakeTransport(), now=at(9, 31, 12), session=FakeSession(2),
                        io=FakeIO(qty=4, date="20261112", rows=[row]), sc_=self.sell_sc())
        # 5주 중 1주 익절 체결 -> 장부 4주 = 브로커 4주, 평균단가는 그대로 276.73
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual((rep["preflight"]["shares"], rep["preflight"]["avg_cost"]), (4, "276.73"))
        pos = ledger_position(qqqm(5), journal.intents(self.db, "qqqm"))
        self.assertEqual((pos["shares"], pos["avg_cost"]), (4, Decimal("276.73")))
    def test_sell_quantity_is_20_percent_and_needs_no_trend_data(self):
        class TrendIO(FakeIO):
            calls = 0

            def trend(self, strategy):
                TrendIO.calls += 1
                return None
        st = qqqm(10)
        rep = self.run_(st=st, sc_={**sc(10), "sell_enabled": True}, io=TrendIO(qty=10), tr=FakeTransport(), live=False,
                        now=at(9, 31))
        s = [o for o in rep["orders"] if o["slot"] == "S"][0]
        self.assertEqual((s["qty"], s["price"]), (2, "345.91"))                                  # 10주의 20% = 2주, 추세 데이터 없이 확정
        self.assertEqual(TrendIO.calls, 0)                                                       # 일봉(EMA) 조회 안 함
        self.assertEqual(rep["signals"], [])


class NewTickerTests(Base):
    """새 종목 = 전략 클래스 하나. 안전검사/저널/전송/대사는 그대로 재사용되는지 확인."""
    class Tst(BaseStrategy):
        def plan_orders(self, ctx):
            return [OrderPlan("X", "BUY", 1, "LIMIT", Decimal("150.00"), "demo")]

    def tst(self):
        s = {"enabled": True, "symbol": "TST", "exchange": "NYSE",
             "max_order_notional_usd": "400", "initial_position": {"shares": 0, "avg_cost": "0"}}
        return self.Tst("tst", s), s

    def test_new_ticker_reuses_common_modules(self):
        st, s = self.tst()
        tr = FakeTransport()
        rep = run_strategy(st, s, G, self.db, FakeSession(), FakeIO(qty=0, ask="151"), at(11, 0), live=True,
                           transport=tr, arm_token=ARM)
        self.assertEqual(rep["orders"][0]["status"], "ACKED")
        self.assertEqual(journal.intents(self.db)[0]["symbol"], "TST")
        self.assertEqual(tr.calls[0]["symbol"], "TST")

    def test_cash_not_deducted_twice_across_strategies(self):
        """같은 실행에서 앞 전략의 A 가 전송된 뒤, 뒷 전략은 snapshot 을 새로 조회하므로 키움 주문가능액에 그 A 가 이미 들어 있다.
        엔진이 앞 전략의 접수 주문을 다시 빼면 안 된다 (2026-12-05 실측, K2 12/3·12/4 현금부족 재현 방지)."""
        self.run_(tr=FakeTransport(), io=FakeIO(cash="700"))               # QQQM B+A = 586.37 접수 (키움 700 은 이미 차감 반영한 값)
        st, s = self.tst()
        rep = run_strategy(st, s, G, self.db, FakeSession(), FakeIO(qty=0, ask="151", cash="700"), at(15, 36),
                           live=True, transport=FakeTransport(response={"return_code": 0, "ord_no": "000099999"}), arm_token=ARM)
        self.assertEqual(rep["orders"][0]["status"], "ACKED")              # 700 에서 586 을 또 빼지 않는다

    def test_cash_own_orders_still_deducted_within_run(self):
        """같은 전략이 한 실행에서 여러 주문을 낼 때는 앞 주문 금액을 cash_left 에서 뺀다 (키움 숫자는 실행 시작 시점 값)."""
        rep = self.run_(tr=FakeTransport(response={"return_code": 0, "ord_no": "000055555"}), io=FakeIO(cash="400"), now=at(15, 35))
        sts = [o["status"] for o in rep["orders"]]
        self.assertIn("SKIPPED_INSUFFICIENT_ORDERABLE_CASH", sts)          # B+A 586 > 400: 하나는 나가고 나머지는 현금 부족

    def test_sent_after_helper(self):
        from datetime import timezone
        from qt.core.engine import _sent_after
        t0 = datetime(2026, 12, 4, 20, 30, tzinfo=timezone.utc)
        self.assertTrue(_sent_after({"sent_utc": "2026-12-04T20:31:00+00:00"}, t0))
        self.assertFalse(_sent_after({"sent_utc": "2026-12-04T20:29:00+00:00"}, t0))
        self.assertFalse(_sent_after({"sent_utc": None}, t0))
        self.assertFalse(_sent_after({"sent_utc": "garbage"}, t0))

    # ---- 자전거래 회피: 같은 종목 미체결 매도보다 높거나 같은 매수는 키움이 거절한다 ([2000]) -> 엔진이 매수가를 매도가 -0.01 로 낮춘다 ----
    def _open_sell(self, price, strategy_id="other", slot="S", state="ACKED"):
        journal.initialize(self.db)
        plan = OrderPlan(slot, "SELL", 1, "LIMIT", Decimal(price))
        key = journal.reserve(self.db, strategy_id=strategy_id, symbol="QQQM", trading_day=DAY, plan=plan)
        journal.set_state(self.db, key, state, broker_order_no="000088801")

    def _sent(self, tr):
        return {c["slot"]: c["price"] for c in tr.calls}

    def test_buy_lowered_below_open_sell_in_journal(self):
        self._open_sell("300.00")                                          # A 는 ask 282.40 x 1.10 = 310.64 > 300.00
        tr = FakeTransport()
        rep = self.run_(tr=tr, now=at(15, 35))
        self.assertEqual(self._sent(tr)["A"], "299.99")
        self.assertTrue(any("자전거래 회피" in n for n in rep.get("notes", [])))

    def test_buy_unchanged_when_sell_is_higher(self):
        self._open_sell("400.00")
        tr = FakeTransport()
        self.run_(tr=tr, now=at(15, 35))
        self.assertEqual(self._sent(tr)["A"], "310.64")

    def test_buy_already_below_sell_is_unchanged_like_k2(self):
        self._open_sell("310.65")                                          # K2 가 이미 S-0.01 로 낮춘 A(310.64)와 겹쳐도 결과 동일
        tr = FakeTransport()
        rep = self.run_(tr=tr, now=at(15, 35))
        self.assertEqual(self._sent(tr)["A"], "310.64")
        self.assertFalse(any("자전거래 회피" in n for n in rep.get("notes", [])))

    def test_cancelled_or_old_sell_is_ignored(self):
        self._open_sell("300.00", state="CANCELLED")
        tr = FakeTransport()
        self.run_(tr=tr, now=at(15, 35))
        self.assertEqual(self._sent(tr)["A"], "310.64")

    def test_kiwoom_open_sell_from_app_lowers_buy(self):
        io = FakeIO()
        orig = io.snapshot

        def snap(strategy, sc_):
            sn = orig(strategy, sc_)
            sn.open_order_nos = ("000123456",)
            return sn
        io.snapshot = snap
        io.rows = [{"ord_dt": DAY, "ord_no": "000123456", "stk_cd": "QQQM", "slby_tp_nm": "매도", "ord_qty": "1", "cntr_qty": "0",
                    "ord_remnq": "1", "cncl_qty": "0", "ord_uv": "305.00"}]
        tr = FakeTransport()
        self.run_(tr=tr, io=io, now=at(15, 35))
        self.assertEqual(self._sent(tr)["A"], "304.99")                    # 앱에서 낸 매도 기준

    def test_lowest_open_sell_includes_plans_of_this_run(self):
        from qt.core.engine import lowest_open_sell
        plans = [OrderPlan("S", "SELL", 1, "LIMIT", Decimal("250.00")), OrderPlan("A", "BUY", 1, "LOC", Decimal("310.64"))]
        st = qqqm()
        journal.initialize(self.db)
        snap = FakeIO().snapshot(st, sc())
        self.assertEqual(lowest_open_sell(st, self.db, DAY, [], snap, plans, set(), True, {"sell_enabled": True}), Decimal("250.00"))
        self.assertIsNone(lowest_open_sell(st, self.db, DAY, [], snap, plans, {"S"}, True, {"sell_enabled": True}))   # 이미 나간 슬롯
        self.assertIsNone(lowest_open_sell(st, self.db, DAY, [], snap, plans, set(), True, {"sell_enabled": False}))  # 매도 꺼짐이면 안 나감

    # ---- A 에 돈이 모자랄 때 같은 전략의 미체결 B 를 취소하고 A 를 낸 뒤, 남은 돈으로 B2 를 다시 낸다 (params.cancel_b_for_a) ----
    def _seed_open_b(self, qty=5, price="120.00"):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day=DAY, plan=OrderPlan("B", "BUY", qty, "LIMIT", Decimal(price), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000077701", expect=("UNKNOWN",))
        return k

    def _cancel_env(self, cash="100"):
        class SIO(FakeIO):
            pass
        io = SIO(cash=cash, open_orders=1)
        tr = FakeTransport()
        sends = []

        def build_cancel(strategy, no, live=True):
            return {"cancel": no}

        def send(req):
            sends.append(req)
            if "cancel" in req:
                io.open_orders = 0
                io.cash = str(Decimal(io.cash) + Decimal("600.00"))        # 취소로 B 5주 x 120.00 이 풀린다 (키움 주문가능액은 접수 매수를 이미 뺀 값)
                return {"return_code": 0}
            io.cash = str(Decimal(io.cash) - Decimal(req["price"]) * 1)
            return {"return_code": 0, "ord_no": "00009%04d" % len(sends)}
        tr.build_cancel, tr.send = build_cancel, send
        return io, tr, sends

    def test_cancel_b_for_a_then_a_then_b2(self):
        self._seed_open_b()
        io, tr, sends = self._cancel_env(cash="100")
        rep = self.run_(st=qqqm(cancel_b_for_a=True), sc_=sc(1, cancel_b_for_a=True), tr=tr, io=io, now=at(15, 35))
        kinds = ["cancel" if "cancel" in x else x["slot"] for x in sends]
        self.assertEqual(kinds, ["cancel", "A", "B2"])
        by = {i["slot"]: i for i in journal.intents(self.db)}
        self.assertEqual(by["B"]["state"], "CANCELLED")
        self.assertEqual((by["A"]["state"], by["A"]["qty"]), ("ACKED", 1))
        self.assertEqual((by["B2"]["state"], by["B2"]["qty"], by["B2"]["limit_price"]), ("ACKED", 3, "120.00"))   # 남은 돈 389.36 으로 5주 중 3주
        self.assertEqual(rep["broker_orders_sent"], 3)

    def test_cancel_b_for_a_default_off(self):
        self._seed_open_b()
        io, tr, sends = self._cancel_env(cash="100")
        rep = self.run_(st=qqqm(), tr=tr, io=io, now=at(15, 35))
        self.assertEqual(sends, [])                                        # 기본 꺼짐: 예전처럼 A 는 현금부족으로 건너뜀
        self.assertIn("SKIPPED_INSUFFICIENT_ORDERABLE_CASH", [o.get("status") for o in rep["orders"]])
        self.assertEqual({i["slot"]: i["state"] for i in journal.intents(self.db)}, {"B": "ACKED"})

    def test_cancel_b_for_a_not_enough_even_after_cancel(self):
        self._seed_open_b(qty=1)                                           # 아래에서 B 가격을 50 으로 낮춰 풀리는 돈을 줄인다
        with __import__("contextlib").closing(__import__("sqlite3").connect(self.db)) as con:
            con.execute("UPDATE intents SET limit_price='50.00' WHERE slot='B'"); con.commit()     # 풀리는 돈 50 -> 100+50 < 310.64
        io, tr, sends = self._cancel_env(cash="100")
        rep = self.run_(st=qqqm(cancel_b_for_a=True), sc_=sc(1, cancel_b_for_a=True), tr=tr, io=io, now=at(15, 35))
        self.assertEqual(sends, [])                                        # 취소해도 A 가 안 들어가면 B 를 건드리지 않는다
        self.assertEqual({i["slot"]: i["state"] for i in journal.intents(self.db)}, {"B": "ACKED"})

    def test_cancel_b_for_a_dry_run_does_not_cancel(self):
        self._seed_open_b()
        io, tr, sends = self._cancel_env(cash="100")
        rep = self.run_(st=qqqm(cancel_b_for_a=True), sc_=sc(1, cancel_b_for_a=True), tr=tr, io=io, now=at(15, 35), live=False)
        self.assertEqual(sends, [])
        self.assertTrue(any("미체결 B 를 취소" in n for n in rep.get("notes", [])))

    def test_cancel_b_for_a_no_b2_when_leftover_cannot_buy_one_share(self):
        # [2026-12-08] A 를 낸 뒤 남은 돈으로 B 1주(120.00)도 못 사면: 취소 -> A 는 나가고, B2 는 내지 않고 메모만 남긴다
        self._seed_open_b()
        io, tr, sends = self._cancel_env(cash="-200")                     # 취소로 600 이 풀려 400 -> A 310.64 -> 남은 89.36 < 120.00
        rep = self.run_(st=qqqm(cancel_b_for_a=True), sc_=sc(1, cancel_b_for_a=True), tr=tr, io=io, now=at(15, 35))
        kinds = ["cancel" if "cancel" in x else x["slot"] for x in sends]
        self.assertEqual(kinds, ["cancel", "A"])
        by = {i["slot"]: i for i in journal.intents(self.db)}
        self.assertEqual((by["B"]["state"], by["A"]["state"]), ("CANCELLED", "ACKED"))
        self.assertNotIn("B2", by)
        self.assertTrue(any("B 재주문 없음" in n for n in rep.get("notes", [])))

    def test_duplicate_symbol_rejected(self):
        with self.assertRaises(Blocked):
            validate_config({"strategies": {"a": sc(), "b": sc()}})


class CycleStartTests(Base):
    def test_day1_is_first_sent_buy_day(self):
        fs = FakeSession()
        self.run_(tr=FakeTransport(), now=at(10, 0), session=fs)               # 첫 주문(B) 전송: 1일차
        self.assertEqual(fs.starts[-1], "2026-11-11")                          # 전송 이력 없을 때는 오늘
        fs2 = FakeSession(2)
        self.run_(live=False, io=FakeIO(date="20261112", open_orders=0, rows=[
            {"ord_dt": DAY, "ord_no": journal.intents(self.db)[0]["broker_order_no"], "stk_cd": "QQQM",
             "slby_tp_nm": "매수", "ord_qty": "1", "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"}]),
                  now=at(10, 0, 12), session=fs2)
        self.assertEqual(fs2.starts[-1], "2026-11-11")                         # 이후엔 첫 전송일이 1일차 고정

    def test_no_orders_sent_means_today_is_day1(self):
        fs = FakeSession()
        self.run_(live=False, tr=FakeTransport(), now=at(10, 0, 12), session=fs, io=FakeIO(date="20261112"))
        self.assertEqual(fs.starts[-1], "2026-11-12")

    def test_rejected_only_does_not_start_cycle(self):
        self.run_(tr=FakeTransport(response={"return_code": 1234}), now=at(10, 0))        # 거절 -> 매수 아님
        fs = FakeSession()
        self.run_(live=False, tr=FakeTransport(), now=at(10, 0, 12), session=fs, io=FakeIO(date="20261112"))
        self.assertEqual(fs.starts[-1], "2026-11-12")

    def test_explicit_cycle_start_overrides(self):
        fs = FakeSession()
        self.run_(live=False, tr=FakeTransport(), now=at(10, 0), session=fs, sc_={**sc(), "cycle_start_date": "2026-11-02"})
        self.assertEqual(fs.starts[-1], "2026-11-02")

    def test_old_first_live_date_key_is_ignored_with_note(self):
        rep = self.run_(live=False, tr=FakeTransport(), sc_={**sc(), "first_live_date": "2026-11-11"})
        self.assertIn("first_live_date", rep["notes"][0])


class FlatAccountTests(Base):
    SELL = {"ord_dt": DAY, "ord_no": "000011111", "stk_cd": "QQQM", "slby_tp_nm": "매도",
            "ord_qty": "1", "cntr_qty": "1", "ord_remnq": "0", "cntr_uv": "284.00"}

    def test_manual_sell_then_a_order_goes_out(self):
        tr = FakeTransport()
        rep = self.run_(tr=tr, io=FakeIO(qty=0, rows=[self.SELL]))
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual([c["slot"] for c in tr.calls], ["A"])                 # B 는 없음, A(LOC) 만
        self.assertIn("수동 매도 감지", rep["notes"][0])
        self.assertEqual(rep["preflight"]["shares"], 0)
        self.assertEqual(journal.last_rebase(self.db, "qqqm")["shares"], 0)
        rep2 = self.run_(tr=tr, io=FakeIO(qty=0, open_orders=1, rows=[self.SELL]), now=at(15, 40))
        self.assertEqual((rep2["status"], len(tr.calls)), ("OK", 1))           # 재실행해도 추가 주문 없음

    def test_zero_without_sell_evidence_blocks(self):
        tr = FakeTransport()
        rep = self.run_(tr=tr, io=FakeIO(qty=0, rows=[]))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("NO_MATCHING_SELL_IN_HISTORY", rep["reason"])
        self.assertEqual(tr.calls, [])

    def test_zero_with_open_journal_order_blocks(self):
        tr = FakeTransport()
        self.run_(tr=tr, now=at(10, 0))                                        # B 접수
        rep = self.run_(tr=FakeTransport(), io=FakeIO(qty=0, open_orders=1, rows=[self.SELL]), now=at(10, 5))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("OPEN_ORDERS", rep["reason"])

    def test_after_rebase_fill_sets_new_average_and_b_returns(self):
        tr = FakeTransport()
        self.run_(tr=tr, io=FakeIO(qty=0, rows=[self.SELL]))                    # A 접수
        a = [i for i in journal.intents(self.db) if i["slot"] == "A"][0]
        fill = {"ord_dt": DAY, "ord_no": a["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매수",
                "ord_qty": "1", "cntr_qty": "1", "ord_remnq": "0", "cntr_uv": "285.00"}
        rep = self.run_(live=False, tr=FakeTransport(), io=FakeIO(qty=1, date="20261112", rows=[self.SELL, fill]),
                        now=at(10, 0, 12), session=FakeSession(2))
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual(rep["preflight"]["avg_cost"], "285.00")
        self.assertEqual({o["slot"]: o["price"] for o in rep["orders"]}["B"], "284.00")



class ReportTests(Base):
    def test_report_shows_orders_fills_and_status(self):
        from qt.report import build_report, last_run_status
        tr = FakeTransport()
        self.run_(tr=tr)                                                        # B, A 접수
        rows = journal.intents(self.db, "qqqm")
        a = [i for i in rows if i["slot"] == "A"][0]
        b = [i for i in rows if i["slot"] == "B"][0]
        row = lambda it, f, px: {"ord_dt": DAY, "ord_no": it["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매수",
                                 "ord_qty": "1", "cntr_qty": f, "ord_remnq": "0" if f == "1" else "1", "cntr_uv": px}
        hist = [row(a, "1", "283.10"), row(b, "0", "0")]
        snap = FakeIO(qty=2).snapshot(qqqm(), sc())
        txt = build_report(qqqm(), rows, hist, snap, at(17, 30, 12), 7, ("OK", None), {"shares": 2})
        self.assertIn("체결 1/1 @ 283.10", txt)                                  # A 체결
        self.assertIn("미체결(장 마감, 소멸)", txt)                              # B: 키움 내역상 0체결, 장 마감 후
        self.assertIn("키움 2주", txt)
        txt2 = build_report(qqqm(), rows, [row(a, "1", "283.10")], snap, at(10, 0, 12), 7, None, None)
        self.assertIn("키움 내역 없음", txt2)                                    # B 내역이 키움에 없으면 그대로 표시

    def test_report_without_broker_history_and_rejected(self):
        from qt.report import build_report
        self.run_(tr=FakeTransport(response={"return_code": 1234}))
        rows = journal.intents(self.db, "qqqm")
        txt = build_report(qqqm(), rows, [], None, at(16, 30), 7, ("BLOCKED", "X"), None)
        self.assertIn("거절됨", txt)
        self.assertIn("BLOCKED", txt)
        self.assertIn("조회 실패", txt)

    def test_last_run_status_parses_log(self):
        from qt.report import last_run_status
        p = Path(self._td.name) / "l.log"
        p.write_text('[\n  {\n    "orders": [{\n          "status": "ACKED"\n        }],\n    "status": "OK"\n  }\n]\n'
                     '[\n  {\n    "status": "BLOCKED",\n    "reason": "UNRESOLVED"\n  }\n]\n')
        self.assertEqual(last_run_status(p), ("BLOCKED", "UNRESOLVED"))


class MailTests(Base):
    class FakeSMTP:
        log = []

        def __init__(self, host, port, timeout=0, context=None):
            self.log.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            self.log.append(("starttls",))

        def login(self, u, pw):
            self.log.append(("login", u, pw))

        def send_message(self, msg):
            self.log.append(("send", msg["From"], msg["To"], msg["Subject"], msg.get_content()))

    def cfg(self, port=587):
        return {"host": "smtp.naver.com", "port": port, "user": "a@naver.com", "password": "SECRETPW", "to": "a@naver.com"}

    def test_send_starttls_587_and_content(self):
        from qt.mail_report import send
        self.FakeSMTP.log = []
        send(self.cfg(), "제목", "본문 내용", smtp_factory=self.FakeSMTP)
        kinds = [x[0] for x in self.FakeSMTP.log]
        self.assertEqual(kinds, ["connect", "starttls", "login", "send"])
        sent = self.FakeSMTP.log[-1]
        self.assertEqual((sent[1], sent[2], sent[3]), ("a@naver.com", "a@naver.com", "제목"))
        self.assertIn("본문 내용", sent[4])
        self.assertNotIn("SECRETPW", sent[4])                                     # 비밀번호가 메일 본문에 들어가지 않음

    def test_send_ssl_465_has_no_starttls(self):
        from qt.mail_report import send
        self.FakeSMTP.log = []
        send(self.cfg(465), "s", "b", smtp_factory=self.FakeSMTP)
        self.assertNotIn("starttls", [x[0] for x in self.FakeSMTP.log])

    def test_ssl_verification_is_always_on(self):
        import ssl
        from qt.mail_report import make_ssl_context
        ctx = make_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_missing_or_incomplete_config(self):
        from qt.mail_report import load_mail_cfg
        with self.assertRaises(RuntimeError):
            load_mail_cfg(Path(self._td.name) / "none.json")
        p = Path(self._td.name) / "m.json"
        p.write_text(json.dumps({"host": "h", "port": 587, "user": "u", "to": "t"}))
        with self.assertRaises(RuntimeError):
            load_mail_cfg(p)


class ArmStatusTests(Base):
    def test_status_days_left_and_states(self):
        from qt.core.safety import arm_status
        n = at(10, 0)                                                            # 2026-11-12 NY 아님: at() 은 11-11
        self.assertEqual(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261118", n)["days_left"], 7)
        self.assertEqual(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261111", n)["days_left"], 0)
        self.assertEqual(arm_status("I_ACCEPT_REAL_ORDERS_20261111", n)["state"], "daily")
        self.assertEqual(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261110", n)["state"], "expired")
        self.assertEqual(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20270101", n)["state"], "invalid")   # 31일 초과
        self.assertEqual(arm_status(None, n)["state"], "none")
        self.assertEqual(arm_status("garbage", n)["state"], "invalid")

    def test_status_matches_arm_ok(self):
        from qt.core.safety import arm_status
        n = at(10, 0)
        for tok in ("I_ACCEPT_REAL_ORDERS_UNTIL_20261118", "I_ACCEPT_REAL_ORDERS_20261111",
                    "I_ACCEPT_REAL_ORDERS_UNTIL_20261110", "I_ACCEPT_REAL_ORDERS_UNTIL_20270101", None, "x"):
            self.assertEqual(arm_ok(tok, n), arm_status(tok, n)["state"] in ("ok", "daily"), tok)   # 두 판정이 항상 일치

    def test_report_arm_line_and_warning(self):
        from qt.core.safety import arm_status
        from qt.report import arm_line, build_report
        n = at(10, 0)
        ok = arm_line(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261118", n))
        self.assertIn("만료까지 7일 남음", ok)
        self.assertNotIn("⚠", ok)
        soon = arm_line(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261113", n))
        self.assertIn("만료까지 2일 남음", soon)
        self.assertIn("⚠", soon)
        self.assertIn("갱신:", soon)
        self.assertIn("만료됨", arm_line(arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261110", n)))
        self.assertIn("없음", arm_line(arm_status(None, n)))
        txt = build_report(qqqm(), [], [], None, n, 7, None, None, arm_status("I_ACCEPT_REAL_ORDERS_UNTIL_20261118", n))
        self.assertIn("[허용 토큰] 만료까지 7일 남음", txt)


class BrokerSnapshotTests(unittest.TestCase):
    """실계좌에서 얻은 잔고 행(2026-11-12, A 체결 당일)을 그대로 사용한 파싱 테스트."""
    ROW_AFTER_FILL = {"stk_cd": "QQQM", "qty": "000000000001", "poss_qty": "000000000002",
                      "sell_alowq": "000000000002", "pred_cntr_sellq": "000000000000", "pred_cntr_buyq": "000000000000",
                      "tdy_cntr_sellq": "000000000000", "tdy_cntr_buyq": "000000000001",
                      "frgn_stk_book_uv": "280.0600", "now_pric": "283.4877", "evlt_amt": "566.9754"}
    ROW_BEFORE = {"stk_cd": "QQQM", "qty": "000000000001", "poss_qty": "000000000001", "sell_alowq": "000000000001",
                  "frgn_stk_book_uv": "276.7300", "now_pric": "283.1090", "evlt_amt": "283.1090"}

    def io(self, row):
        from qt.core.broker import KiwoomIO
        io = KiwoomIO.__new__(KiwoomIO)
        io.profile, io.exe = "p", "/x/kiwoomcli"

        def cli(*args, allow_empty_open_orders=False):
            key = " ".join(args[:2])
            return {"accounts balance": {"result_list": [row] if row else []},
                    "accounts open-orders": {"result_list": []},
                    "accounts cash": {"result_list": [{"crnc_code": "USD", "fc_ord_alowa": "1000.00"}]},
                    "accounts cash-detail": {"d0_setl_dt": "20261112"},
                    "orderbooks list": {"stk_cd": "QQQM", "sel_1bid": "+283.50", "buy_1bid": "283.40", "dt": "20261112"}}[key]
        io._cli = cli
        return io

    def test_uses_poss_qty_including_todays_fill(self):
        snap = self.io(self.ROW_AFTER_FILL).snapshot(qqqm(), {"avg_cost_field": "frgn_stk_book_uv"})
        self.assertEqual((snap.broker_qty, snap.broker_poss_qty), (2, 2))          # qty(1)가 아니라 poss_qty(2)
        self.assertEqual(snap.broker_avg_cost, Decimal("280.0600"))
        self.assertEqual(snap.last_price, Decimal("283.4877"))

    def test_before_fill_and_no_row(self):
        snap = self.io(self.ROW_BEFORE).snapshot(qqqm(), {"avg_cost_field": "frgn_stk_book_uv"})
        self.assertEqual(snap.broker_qty, 1)
        flat = self.io(None).snapshot(qqqm(), {})
        self.assertEqual((flat.broker_qty, flat.last_price), (0, None))

    def test_inconsistent_evaluation_amount_blocks(self):
        bad = dict(self.ROW_AFTER_FILL, evlt_amt="283.4877")                       # 2주인데 평가금액은 1주분
        with self.assertRaises(Blocked):
            self.io(bad).snapshot(qqqm(), {})

    def test_engine_runs_with_real_row_shape(self):
        """장부 2주(시드 1 + A 체결 1)와 키움 poss_qty 2주가 맞아 멈추지 않는다."""
        td = tempfile.TemporaryDirectory()
        db = Path(td.name) / "j.sqlite3"
        try:
            tr = FakeTransport()
            run_strategy(qqqm(), sc(), G, db, FakeSession(), FakeIO(), at(15, 35), live=True, transport=tr, arm_token=ARM)
            a = [i for i in journal.intents(db) if i["slot"] == "A"][0]
            b = [i for i in journal.intents(db) if i["slot"] == "B"][0]
            mk = lambda it, f, rem, px: {"ord_dt": DAY, "ord_no": it["broker_order_no"], "stk_cd": "QQQM",
                                         "slby_tp_nm": "매수", "ord_qty": "1", "cntr_qty": f, "ord_remnq": rem, "cntr_uv": px}
            io = self.io(self.ROW_AFTER_FILL)
            io.orders = lambda strategy: [mk(a, "1", "0", "283.10"), mk(b, "0", "1", "0")]
            rep = run_strategy(qqqm(), {**sc(), "avg_cost_field": "frgn_stk_book_uv"}, G, db, FakeSession(2), io,
                               at(10, 0, 12), live=False, transport=FakeTransport())
        finally:
            td.cleanup()
        self.assertNotEqual(rep["status"], "BLOCKED", rep)


class TrendTests(Base):
    @staticmethod
    def rows(n, start_price=250.0, step=0.5, last_day=(2026, 11, 12), include_today=True):
        """실제 키움 일봉 응답 형태(최신 날짜 먼저, cur_prc/dt) 로 n 개 완결 봉 + (선택) 오늘 진행 봉 생성."""
        from datetime import date, timedelta
        out, d, price = [], date(*last_day), start_price + step * n
        for i in range(n):
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            out.append({"cur_prc": f"{price:.4f}", "dt": d.strftime("%Y%m%d"), "open_pric": "1", "pred_pre": "+0.1"})
            d -= timedelta(days=1); price -= step
        return out

    def test_ema_matches_pandas_style_definition(self):
        from qt.core.indicators import ema
        vals = [Decimal(x) for x in (10, 11, 12, 13)]
        a = Decimal(2) / 21
        exp = Decimal(10)
        for v in vals[1:]:
            exp = a * v + (1 - a) * exp
        self.assertEqual(ema(vals, 20), exp)
        self.assertTrue(abs(ema([Decimal(5)] * 50, 60) - Decimal(5)) < Decimal("1e-20"))      # 상수 열의 EMA 는 그 상수

    def test_compute_trend_excludes_today_and_detects_uptrend(self):
        from datetime import date
        from qt.core.indicators import compute_trend
        rows = self.rows(120)
        today_row = {"cur_prc": "999.0000", "dt": "20261113", "open_pric": "1"}          # 오늘 진행 봉: 무시되어야 함
        tr = compute_trend([today_row] + rows, date(2026, 11, 13))
        self.assertEqual(tr["last_date"], "2026-11-12")
        self.assertEqual(tr["previous_close"], Decimal(rows[0]["cur_prc"]))
        self.assertTrue(tr["previous_close"] > tr["ema60"] and tr["ema20"] > tr["ema60"])   # 상승 추세
        self.assertTrue(tr["bars"] >= 90)

    def test_downtrend_and_order_independence(self):
        from datetime import date
        from qt.core.indicators import compute_trend
        rows = self.rows(120, start_price=400.0, step=-0.5)
        tr = compute_trend(rows, date(2026, 11, 13))
        self.assertFalse(tr["previous_close"] > tr["ema60"] and tr["ema20"] > tr["ema60"])
        self.assertEqual(tr["last_date"], "2026-11-12")
        self.assertEqual(compute_trend(list(reversed(rows)), date(2026, 11, 13))["ema20"], tr["ema20"])

    def test_insufficient_stale_or_garbage_returns_none(self):
        from datetime import date
        from qt.core.indicators import compute_trend
        self.assertIsNone(compute_trend(self.rows(50), date(2026, 11, 13)))             # 90개 미만
        self.assertIsNone(compute_trend(self.rows(120, last_day=(2026, 10, 20)), date(2026, 11, 13)))   # 너무 오래됨
        bad = self.rows(120); bad[3]["cur_prc"] = "abc"
        self.assertIsNone(compute_trend(bad, date(2026, 11, 13)))
        self.assertIsNone(compute_trend(None, date(2026, 11, 13)))

    def test_kiwoomio_trend_with_stubbed_cli_without_return_code(self):
        from qt.core.broker import KiwoomIO
        io = KiwoomIO.__new__(KiwoomIO)
        io.profile, io.exe = "p", "/x/kiwoomcli"
        calls = []

        def cli(*args, **kw):
            calls.append((args, kw))
            return {"result_list": self.rows(120)}                                       # 실제 응답처럼 return_code 없음
        io._cli = cli
        from datetime import datetime as dt
        import qt.core.broker as br
        real = br.datetime
        try:
            class Fixed(real):
                @classmethod
                def now(cls, tz=None):
                    return real(2026, 11, 13, 9, 31, tzinfo=tz)
            br.datetime = Fixed
            tr = io.trend(qqqm())
        finally:
            br.datetime = real
        self.assertIsNotNone(tr)
        self.assertEqual(calls[0][0][:2], ("candles", "stock-daily"))
        self.assertIn("raw", calls[0][0])
        self.assertFalse(calls[0][1]["require_code"])

    def test_engine_places_20_percent_sell_once_and_no_trend_fetch(self):
        class TrendIO(FakeIO):
            n = 0

            def trend(self, strategy):
                TrendIO.n += 1
                return {"previous_close": "350", "ema20": "340", "ema60": "320"}
        s8 = {**sc(10), "sell_enabled": True}
        tr = FakeTransport()
        rep = self.run_(st=qqqm(10), sc_=s8, io=TrendIO(qty=10), tr=tr, now=at(9, 31))
        s = [o for o in rep["orders"] if o["slot"] == "S"][0]
        self.assertEqual((s["status"], s["qty"], TrendIO.n), ("ACKED", 2, 0))
        again = self.run_(st=qqqm(10), sc_=s8, io=TrendIO(qty=10, open_orders=1, sellable=8), tr=tr, now=at(9, 36))
        self.assertEqual(again["status"], "OK", again)
        self.assertEqual(len([c for c in tr.calls if c["slot"] == "S"]), 1)                       # 같은 날 두 번 나가지 않음


class OrderQtyParamTests(Base):
    def test_default_qty_is_one_and_params_change_it(self):
        rep = self.run_(tr=FakeTransport(), live=False, now=at(15, 35))
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 1, "B": 1})
        st = qqqm(1, a_qty=2, b_qty=2)
        rep = self.run_(st=st, sc_=sc(1, a_qty=2, b_qty=2), tr=FakeTransport(), live=False, now=at(15, 35))
        self.assertEqual({o["slot"]: o["qty"] for o in rep["orders"] if o["slot"] in "AB"}, {"A": 2, "B": 2})

    def test_invalid_qty_blocked(self):
        for bad in (0, -1, 11, 1.5, "2", True):
            with self.assertRaises(Blocked):
                qqqm(1, a_qty=bad).plan_orders(self._ctx())

    def _ctx(self):
        from qt.core.types import Ctx
        n = at(15, 35)
        return Ctx(now_ny=n, session_open=n, session_close=n.replace(hour=16, minute=0), cycle_no=1, cycle_day=1, shares=1,
                   avg_cost=Decimal("276.73"), ask=Decimal("282.40"), bid=Decimal("282.38"), last_price=Decimal("283"))

    def test_notional_cap_scales_with_qty(self):
        g = {**G}
        s2 = {**sc(1, a_qty=2, b_qty=2), "max_order_notional_usd": "400"}
        rep = self.run_(st=qqqm(1, a_qty=2, b_qty=2), sc_=s2, tr=FakeTransport(), live=False, now=at(15, 35), g=g)
        self.assertTrue(all(o["status"] == "SKIPPED_OVER_NOTIONAL_CAP" for o in rep["orders"] if o["slot"] in "AB"))
        s3 = {**s2, "max_order_notional_usd": "1200"}
        rep = self.run_(st=qqqm(1, a_qty=2, b_qty=2), sc_=s3, tr=FakeTransport(), live=False, now=at(15, 35), g=g)
        self.assertTrue(all(o["status"] == "DRY_RUN_NOT_SENT" for o in rep["orders"] if o["slot"] in "AB"))


class SkipNoticeTests(Base):
    def cap_sc(self, cap="300"):
        return {**sc(), "max_order_notional_usd": cap}

    def test_live_records_skip_once_and_dry_run_does_not(self):
        self.run_(tr=FakeTransport(), live=False, now=at(15, 35), sc_=self.cap_sc())
        self.assertEqual(journal.recent_skips(self.db, "qqqm", "20260101"), [])         # dry-run 은 기록 안 함
        tr = FakeTransport()
        self.run_(tr=tr, now=at(15, 35), sc_=self.cap_sc())                              # A 310.64 > 한도 300
        self.run_(tr=tr, io=FakeIO(open_orders=1), now=at(15, 40), sc_=self.cap_sc())    # 재실행해도 중복 기록 없음
        sk = journal.recent_skips(self.db, "qqqm", "20260101")
        self.assertEqual([(k["slot"], k["reason"]) for k in sk], [("A", "SKIPPED_OVER_NOTIONAL_CAP")])
        self.assertIn('"cap": "300"', sk[0]["detail"])

    def test_report_lists_skip_with_remedy_and_hides_if_later_placed(self):
        from qt.report import build_report
        self.run_(tr=FakeTransport(), now=at(15, 35), sc_=self.cap_sc())
        sk = journal.recent_skips(self.db, "qqqm", "20260101")
        rows = journal.intents(self.db, "qqqm")
        txt = build_report(qqqm(), rows, [], None, at(17, 0), 7, None, None, None, sk)
        self.assertIn("주문이 나가지 못한 건", txt)
        self.assertIn("주문당 한도 초과 (주문금액 $310.64 > 한도 $300)", txt)
        self.assertIn("set_cap.sh", txt)
        placed = [{"trading_day": DAY, "slot": "A"}]                                      # 같은 날 A 가 나중에 나갔다면 안내하지 않음
        from qt.report import skip_lines
        self.assertEqual(skip_lines(sk, rows + placed), [])

    def test_cash_shortage_is_reported(self):
        from qt.report import build_report
        self.run_(tr=FakeTransport(), io=FakeIO(cash="100"), now=at(15, 35))
        txt = build_report(qqqm(), [], [], None, at(17, 0), 7, None, None, None,
                           journal.recent_skips(self.db, "qqqm", "20260101"))
        self.assertIn("주문가능 현금 부족", txt)
        self.assertIn("사용 가능 $100.00", txt)

    def test_no_skip_section_when_orders_fine(self):
        from qt.report import build_report
        self.run_(tr=FakeTransport(), now=at(15, 35))
        txt = build_report(qqqm(), [], [], None, at(17, 0), 7, None, None, None, journal.recent_skips(self.db, "qqqm", "20260101"))
        self.assertNotIn("주문이 나가지 못한 건", txt)


class ReportAllTests(Base):
    def test_enabled_ids_and_render_all_isolates_failures(self):
        from qt.report import enabled_ids, render_all
        cfg = {"strategies": {"qqqm": {"enabled": True}, "qld": {"enabled": False}, "tqqq": {"enabled": True}}}
        self.assertEqual(enabled_ids(cfg), ["qqqm", "tqqq"])
        p = Path(self._td.name) / "c.json"
        cfg2 = {"global": {"journal_path": str(self.db)}, "strategies": {"nope": {"enabled": True, "symbol": "X"}}}
        p.write_text(json.dumps(cfg2))
        with mock.patch("qt.ichimoku_view.section", return_value="=== 일목균형표(구름대) 현황 ==="):      # 실제 키움 조회 방지
            out = render_all(p, "all")
        self.assertIn("nope 리포트 생성 실패", out)
        self.assertIn("일목균형표(구름대) 현황", out)                                  # 본문 뒤에 구름대 문단이 붙음
        with mock.patch("qt.ichimoku_view.section", side_effect=RuntimeError("x")):
            self.assertIn("nope 리포트 생성 실패", render_all(p, "all"))                 # 구름대 계산이 실패해도 본문은 유지                                    # 전략을 못 불러와도 메일 전체가 죽지 않음


class LastRunStatusTests(Base):
    def test_status_and_reason_come_from_the_same_run(self):
        from qt.report import last_run_status
        p = Path(self._td.name) / "l.log"
        older = json.dumps([{"strategy": "qqqm", "status": "NO_ACTION", "reason": "OUTSIDE_REGULAR_SESSION"}], indent=2)
        newer = json.dumps([{"strategy": "qqqm", "status": "OK", "orders": []}], indent=2)
        p.write_text(older + "\n" + newer + "\n")
        self.assertEqual(last_run_status(p, "qqqm"), ("OK", None))                  # 예전 사유가 섞이지 않음

    def test_picks_the_requested_strategy_and_handles_missing_log(self):
        from qt.report import last_run_status
        p = Path(self._td.name) / "l2.log"
        p.write_text(json.dumps([{"strategy": "qqqm", "status": "OK"},
                                 {"strategy": "qld", "status": "BLOCKED", "reason": "X"}], indent=2) + "\n")
        self.assertEqual(last_run_status(p, "qqqm"), ("OK", None))
        self.assertEqual(last_run_status(p, "qld"), ("BLOCKED", "X"))
        self.assertIsNone(last_run_status(Path(self._td.name) / "none.log", "qqqm"))


class PendingSellTests(Base):
    """매도 주문이 접수되면 키움 매도가능수량이 그만큼 줄어든다 (2026-11-13 실계좌에서 확인된 상황)."""
    def s2(self):
        return {**sc(5), "sell_enabled": True}

    def test_pending_sell_locks_sellable_qty_without_blocking_buys(self):
        tr = FakeTransport()
        rep = self.run_(st=qqqm(5), sc_=self.s2(), io=FakeIO(qty=5), tr=tr, now=at(9, 31))         # S 접수
        self.assertEqual([o["slot"] for o in rep["orders"]], ["S"])
        rep2 = self.run_(st=qqqm(5), sc_=self.s2(), io=FakeIO(qty=5, sellable=4, open_orders=1), tr=tr, now=at(9, 46))
        self.assertEqual(rep2["status"], "OK", rep2)                                              # 예전 코드는 여기서 BLOCKED
        self.assertEqual([o["slot"] for o in rep2["orders"]], ["B"])
        self.assertEqual(rep2["orders"][0]["status"], "ACKED")
    def test_sellable_mismatch_without_pending_sell_still_blocks(self):
        rep = self.run_(st=qqqm(5), sc_=self.s2(), io=FakeIO(qty=5, sellable=4), tr=FakeTransport(), now=at(9, 31))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("SELLABLE_QTY_MISMATCH_sellable=4_expected=5_pending_sell=0", rep["reason"])
    def test_sellable_not_reduced_while_sell_pending_blocks(self):
        tr = FakeTransport()
        self.run_(st=qqqm(5), sc_=self.s2(), io=FakeIO(qty=5), tr=tr, now=at(9, 31))                 # S 접수 (매도가능 5 그대로면 이상)
        rep = self.run_(st=qqqm(5), sc_=self.s2(), io=FakeIO(qty=5, sellable=5, open_orders=1), tr=tr, now=at(9, 46))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("SELLABLE_QTY_MISMATCH_sellable=5_expected=4", rep["reason"])
    def test_qty_mismatch_message_unchanged(self):
        rep = self.run_(io=FakeIO(qty=3), tr=FakeTransport(), now=at(9, 31))
        self.assertIn("BROKER_LEDGER_QTY_MISMATCH_broker=3_ledger=1", rep["reason"])


class DisabledStrategyTests(Base):
    def test_disabled_strategy_cannot_go_live_but_dry_run_works(self):
        off = {**sc(), "enabled": False}
        tr = FakeTransport()
        with self.assertRaises(Blocked) as cm:
            self.run_(tr=tr, sc_=off, now=at(15, 35))                                      # live=True
        self.assertIn("STRATEGY_DISABLED_NO_LIVE", str(cm.exception))
        self.assertEqual(tr.calls, [])
        self.assertEqual(journal.intents(self.db), [])                                     # 예약도 남기지 않음
        rep = self.run_(tr=FakeTransport(), sc_=off, now=at(15, 35), live=False)           # dry-run 은 가능
        self.assertEqual(rep["status"], "OK")
        self.assertTrue(any(o["status"] == "DRY_RUN_NOT_SENT" for o in rep["orders"]))

    def test_missing_enabled_key_also_blocks_live(self):
        no_key = {k: v for k, v in sc().items() if k != "enabled"}
        with self.assertRaises(Blocked):
            self.run_(tr=FakeTransport(), sc_=no_key, now=at(15, 35))


class CalSession:
    """평일만 거래일인 단순 달력 (회차 계산 테스트용)."""
    @staticmethod
    def _wd(d):
        return d.weekday() < 5

    def info(self, ny, start):
        from datetime import datetime as dt
        d = ny.date()
        if not self._wd(d):
            return {"is_session": False, "n_sessions": 0}
        s = dt.strptime(start, "%Y-%m-%d").date()
        if s > d:
            raise Blocked("CYCLE_START_DATE_INVALID")
        n, x = 0, s
        while x <= d:
            n += 1 if self._wd(x) else 0
            x += timedelta(days=1)
        return {"is_session": True, "n_sessions": n,
                "open": ny.replace(hour=9, minute=30, second=0, microsecond=0),
                "close": ny.replace(hour=16, minute=0, second=0, microsecond=0)}

    def last_session_on_or_before(self, d):
        while not self._wd(d):
            d -= timedelta(days=1)
        return d

    def next_session(self, day):
        from datetime import datetime as dt
        d = dt.strptime(day, "%Y%m%d").date() + timedelta(days=1)
        while not self._wd(d):
            d += timedelta(days=1)
        return d.isoformat()


class MailCycleAndValueTests(Base):
    def snap(self, **kw):
        base = dict(broker_qty=2, broker_poss_qty=2, broker_avg_cost=Decimal("280.06"), open_orders=0,
                    cash_orderable=Decimal("1000"), ask=Decimal("284"), bid=Decimal("283.9"), quote_date=DAY, cash_date=DAY,
                    last_price=Decimal("283.4877"), book_amount_usd=Decimal("560.12"), book_amount_krw=Decimal("747676"),
                    eval_usd=Decimal("566.9754"), eval_krw=Decimal("756827"), pl_usd=Decimal("4.0454"),
                    pl_rt=Decimal("0.72"), fx_krw_per_usd=Decimal("1334.85"))
        base.update(kw)
        return Snapshot(**base)

    def test_value_lines_show_book_and_eval_and_cap_usage(self):
        from qt.report import value_lines
        lines = value_lines(self.snap(), "100000000")
        self.assertIn("[평가] 매입금액 $560.12 (₩747,676) / 평가금액 $566.98 (₩756,827) / 평가-매입 +$6.86 / "
                      "평가손익(키움 기준, 비용 반영) +$4.05 (+0.72%)", lines[0])
        self.assertIn("₩747,676 / ₩100,000,000 (0.7% 사용, 평가금액은 한도와 무관)", lines[1])
        neg = value_lines(self.snap(pl_usd=Decimal("-4.0454"), pl_rt=Decimal("-0.72")))
        self.assertIn("평가손익(키움 기준, 비용 반영) -$4.05 (-0.72%)", neg[0])
        self.assertEqual(len(neg), 1)                                                   # 한도 미설정이면 [매입한도] 줄 없음
        self.assertEqual(value_lines(self.snap(book_amount_usd=None)), [])
        self.assertEqual(value_lines(None), [])

    def test_valuation_may_exceed_cap_without_affecting_purchase_cap_line(self):
        from qt.report import value_lines
        big_eval = value_lines(self.snap(eval_krw=Decimal("150000000"), eval_usd=Decimal("112000")), "100000000")
        self.assertIn("평가금액 $112,000.00 (₩150,000,000)", big_eval[0])
        self.assertIn("0.7% 사용", big_eval[1])                                           # 평가금액이 1억을 넘어도 매입 한도 사용률은 매입금액 기준

    def _sent_buy(self, day):
        k = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day=day,
                            plan=OrderPlan("A", "BUY", 1, "LOC", Decimal("310")))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="0000" + day[-4:], expect=("UNKNOWN",))

    def test_cycle_view_before_first_buy_and_after(self):
        from qt.report import cycle_view
        journal.initialize(self.db)
        sess = CalSession()
        text, _ = cycle_view(qqqm(), sc(), journal.intents(self.db, "qqqm"), at(9, 0, 13), sess)
        self.assertIn("첫 자동매수 전", text)
        self._sent_buy("20261112")                                                      # 목요일 첫 자동매수 = 1회차
        rows = journal.intents(self.db, "qqqm")
        text, of = cycle_view(qqqm(), sc(), rows, datetime(2026, 11, 13, 17, 0, tzinfo=NY), sess)   # 11/13(금) 장 마감 후
        self.assertEqual(text, "[회차] 사이클 1 · 2회차 (2/40) - 2026-11-13 거래일 기준")
        self.assertEqual((of("20261112"), of("20261113")), ((1, 1), (1, 2)))
        before_open, _ = cycle_view(qqqm(), sc(), rows, datetime(2026, 11, 13, 8, 0, tzinfo=NY), sess)
        self.assertIn("1회차 (1/40) - 2026-11-12", before_open)                          # 장 열리기 전에는 직전 거래일 기준
        weekend, _ = cycle_view(qqqm(), sc(), rows, datetime(2026, 11, 14, 12, 0, tzinfo=NY), sess)
        self.assertIn("2회차 (2/40) - 2026-11-13", weekend)                              # 주말: 마지막 거래일 기준

    def test_cycle_rolls_over_after_40_days_in_view(self):
        from qt.report import cycle_view
        journal.initialize(self.db)
        self._sent_buy("20261102")                                                      # 월요일 시작
        rows = journal.intents(self.db, "qqqm")
        text, _ = cycle_view(qqqm(), sc(), rows, datetime(2027, 1, 4, 17, 0, tzinfo=NY), CalSession())   # 41번째 거래일 근처
        self.assertRegex(text, r"사이클 2 · \d+회차")

    def test_report_has_cycle_line_and_column(self):
        from qt.report import build_report, cycle_view
        journal.initialize(self.db)
        self._sent_buy("20261112")
        rows = journal.intents(self.db, "qqqm")
        now = datetime(2026, 11, 13, 17, 0, tzinfo=NY)
        text_c, of = cycle_view(qqqm(), sc(), rows, now, CalSession())
        txt = build_report(qqqm(), rows, [], self.snap(), now, 7, None, {"shares": 2}, None, None,
                           cycle=text_c, cycle_of=of, total_cap_krw="100000000")
        self.assertIn("[회차] 사이클 1 · 2회차 (2/40)", txt)
        self.assertIn("날짜      회차  구분", txt)
        self.assertRegex(txt, r"20261112\s+1/40")
        self.assertIn("[평가] 매입금액", txt)
        self.assertIn("[매입한도]", txt)


class QqqmCycleTests(Base):
    """QQQM 사이클: 1회차 A 만, 2회차부터 A+B, 40회차 다음 거래일과 익절 체결 다음 거래일이 새 1회차."""
    def seed(self, day, slot, side, qty, filled=0, px="100"):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day=day,
                            plan=OrderPlan(slot, side, qty, "LIMIT", Decimal(px)))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="0000" + day[-4:] + slot, expect=("UNKNOWN",))
        if filled:
            journal.set_meta(self.db, k, fill_price=px)
            journal.set_state(self.db, k, "FILLED", filled_qty=filled)
        else:
            journal.set_state(self.db, k, "CANCELLED")

    def slots(self, rep):
        return {o["slot"] for o in rep["orders"]}

    def test_day1_is_a_only_and_day2_to_40_have_a_and_b(self):
        for n, expect in ((1, {"A", "S"}), (2, {"A", "B", "S"}), (40, {"A", "B", "S"}), (41, {"A", "S"}), (42, {"A", "B", "S"})):
            self.db.unlink(missing_ok=True)
            rep = self.run_(st=qqqm(5), sc_=sc(5), io=FakeIO(qty=5), tr=FakeTransport(), live=False,
                            session=FakeSession(n), now=at(15, 35))
            self.assertEqual(self.slots(rep), expect, f"n={n}")
            self.assertEqual(rep["preflight"]["cycle_day"], (n - 1) % 40 + 1)
    def test_b_not_placed_in_morning_of_day1_but_placed_from_day2(self):
        d1 = self.run_(tr=FakeTransport(), live=False, session=FakeSession(1), now=at(9, 50))
        self.assertNotIn("B", self.slots(d1))
        d2 = self.run_(tr=FakeTransport(), live=False, session=FakeSession(2), now=at(9, 50))
        self.assertIn("B", self.slots(d2))

    def test_take_profit_does_not_reset_cycle_and_blocks_second_take_profit_in_same_cycle(self):
        three = sc(8)
        self.seed("20261105", "A", "BUY", 1)                                          # 첫 자동매수일 = 1회차 (목)
        self.seed("20261111", "S", "SELL", 1, filled=1, px="346")                      # 5회차에 익절 체결 (8주 -> 7주)
        st, cal = qqqm(8), CalSession()
        d = run_strategy(st, three, G, self.db, cal, FakeIO(qty=7, date="20261112"), at(15, 35, 12), live=False,
                         transport=FakeTransport())
        self.assertEqual((d["status"], d["preflight"]["cycle_day"], d["preflight"]["cycle_start"]), ("OK", 6, "2026-11-05"))
        self.assertEqual({o["slot"] for o in d["orders"]}, {"A", "B"})                 # 회차 유지, 이번 사이클에는 매도(S) 없음

    def test_new_cycle_gives_take_profit_chance_again(self):
        three = sc(8)
        self.seed("20261105", "A", "BUY", 1)
        self.seed("20261111", "S", "SELL", 1, filled=1, px="346")
        d41 = date(2026, 11, 5); n = 1
        while n < 41:                                                                   # 41번째 거래일 = 새 사이클 1회차
            d41 += timedelta(days=1)
            n += 1 if d41.weekday() < 5 else 0
        ds = d41.strftime("%Y%m%d")
        st, cal = qqqm(8), CalSession()
        d = run_strategy(st, three, G, self.db, cal, FakeIO(qty=7, date=ds),
                         datetime(d41.year, d41.month, d41.day, 15, 35, tzinfo=NY), live=False, transport=FakeTransport())
        self.assertEqual((d["status"], d["preflight"]["cycle_day"], d["preflight"]["cycle_no"]), ("OK", 1, 2))
        self.assertEqual({o["slot"] for o in d["orders"]}, {"A", "S"})                  # 새 사이클: 1회차(A만) + 익절 기회 복원
        prev = d41 - timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= timedelta(days=1)
        d40 = run_strategy(st, three, G, self.db, cal, FakeIO(qty=7, date=prev.strftime("%Y%m%d")),
                           datetime(prev.year, prev.month, prev.day, 15, 35, tzinfo=NY), live=False, transport=FakeTransport())
        self.assertEqual((d40["preflight"]["cycle_day"], d40["preflight"]["cycle_no"]), (40, 1))
        self.assertEqual({o["slot"] for o in d40["orders"]}, {"A", "B"})               # 40회차: 이번 사이클 익절 이미 했으니 매도 없음

    def test_partial_take_profit_fill_counts_as_the_cycle_take_profit(self):
        self.seed("20261105", "A", "BUY", 1)
        self.seed("20261111", "S", "SELL", 4, filled=1, px="346")                      # 일부(1주)만 체결돼도 익절 1회로 침
        d = run_strategy(qqqm(10), sc(10), G, self.db, CalSession(), FakeIO(qty=9, date="20261112"), at(15, 35, 12),
                         live=False, transport=FakeTransport())
        self.assertNotIn("S", {o["slot"] for o in d["orders"]})

    def test_take_profit_in_previous_cycle_does_not_block(self):
        self.seed("20261102", "A", "BUY", 1)
        self.seed("20261103", "S", "SELL", 1, filled=1, px="346")                      # 1사이클(11/02~) 안의 익절
        d41 = date(2026, 11, 2); n = 1
        while n < 42:
            d41 += timedelta(days=1)
            n += 1 if d41.weekday() < 5 else 0                                          # 42번째 거래일 = 2사이클 2회차
        d = run_strategy(qqqm(8), sc(8), G, self.db, CalSession(), FakeIO(qty=7, date=d41.strftime("%Y%m%d")),
                         datetime(d41.year, d41.month, d41.day, 15, 35, tzinfo=NY), live=False, transport=FakeTransport())
        self.assertIn("S", {o["slot"] for o in d["orders"]})

    def test_take_profit_fill_day_stops_buys_and_next_day_buys_resume(self):
        self.seed("20261105", "A", "BUY", 1)
        self.seed("20261112", "S", "SELL", 1, filled=1, px="346")                      # 오늘(11/12) 익절 체결
        st, s8, cal = qqqm(8), sc(8), CalSession()
        today = run_strategy(st, s8, G, self.db, cal, FakeIO(qty=7, date="20261112"), at(15, 35, 12), live=False,
                             transport=FakeTransport())
        self.assertEqual(today["status"], "OK", today)
        self.assertEqual({o["slot"] for o in today["orders"]}, set())                  # A, B 모두 없음 (S 슬롯은 이미 사용)
        self.assertEqual(today["signals"][0]["signal"], "QQQM_TAKE_PROFIT_FILLED_TODAY")
        nxt = run_strategy(st, s8, G, self.db, cal, FakeIO(qty=7, date="20261113"), at(15, 35, 13), live=False,
                           transport=FakeTransport())
        self.assertEqual({o["slot"] for o in nxt["orders"]}, {"A", "B"})               # 다음 거래일: 같은 사이클에서 매수 재개, 익절은 없음
        self.assertEqual([x for x in nxt["signals"] if not x["signal"].startswith("EXIT_")], [])   # 청산 규칙 안내(EXIT_*)는 제외

    def test_no_take_profit_keeps_original_cycle_start(self):
        self.seed("20261105", "A", "BUY", 1)
        d = run_strategy(qqqm(), sc(), G, self.db, CalSession(), FakeIO(qty=1, date="20261112"), at(15, 35, 12), live=False,
                         transport=FakeTransport())
        self.assertEqual(d["preflight"]["cycle_start"], "2026-11-05")


class SellStatusTests(Base):
    def test_qqqm_status_lines(self):
        st = qqqm(3, exit_enabled=False)                      # 이 테스트는 익절 문구만 본다 (청산 안내 줄은 test_qqqm_exit 에서)
        self.assertEqual(st.sell_status(3, Decimal("279.73"), 0).split(" · [청산]")[0], "[익절] 보유 3주 - 5주 미만이라 익절 주문 없음")
        self.assertEqual(st.sell_status(4, Decimal("280"), 0).split(" · [청산]")[0], "[익절] 보유 4주 - 5주 미만이라 익절 주문 없음")
        self.assertEqual(st.sell_status(10, Decimal("280.00"), 0),
                         "[익절] 보유 10주 - 매일 장 시작에 평균단가 x 1.25 = $350.00 지정가 2주(보유의 20%) 주문")
        self.assertIn("지정가 1주(보유의 20%)", st.sell_status(5, Decimal("100"), 0))                    # 5주부터 1주 매도
        self.assertIn("이번 사이클 익절 완료", st.sell_status(10, Decimal("280"), 1))
        self.assertIn("꺼져 있어", st.sell_status(10, Decimal("280"), 0, sell_enabled=False))
        self.assertEqual(st.sell_status(0, Decimal("0"), 0), "[익절] 보유 없음 - 익절 주문 없음")
        st25 = qqqm(3, tp_sell_fraction="0.25", exit_enabled=False)
        self.assertEqual(st25.sell_status(3, Decimal("100"), 0), "[익절] 보유 3주 - 4주 미만이라 익절 주문 없음")

    def test_qld_and_tqqq_status_lines(self):
        qld = load_strategy("qld", {"symbol": "QLD", "exchange": "NYSE", "params": {}})
        self.assertEqual(qld.sell_status(4, Decimal("100"), 0), "[익절] 보유 4주 - 5주 미만이라 익절 주문 없음")
        self.assertIn("$130.00 지정가 2주(보유의 20%)", qld.sell_status(10, Decimal("100"), 0))
        tq = load_strategy("tqqq", {"symbol": "TQQQ", "exchange": "NASDAQ", "params": {}})
        self.assertEqual(tq.sell_status(8, Decimal("100"), 0),
                         "[익절] 보유 8주 - 매일 장 시작에 평균단가 x 1.12 = $112.00 지정가 전량(8주) 주문")
        self.assertNotIn("익절 완료", tq.sell_status(8, Decimal("100"), 3))                              # TQQQ 는 사이클당 횟수 제한 없음

    def test_report_shows_status_line_after_value_lines_and_cycle_sell_count(self):
        from qt.report import build_report, sold_in_current_cycle
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day="20261105",
                            plan=OrderPlan("A", "BUY", 1, "LOC", Decimal("310")))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000105", expect=("UNKNOWN",))
        rows = journal.intents(self.db, "qqqm")
        now = datetime(2026, 11, 13, 17, 0, tzinfo=NY)
        cal = CalSession()
        self.assertEqual(sold_in_current_cycle(qqqm(), sc(), rows, now, cal), 0)
        s = journal.reserve(self.db, strategy_id="qqqm", symbol="QQQM", trading_day="20261111",
                            plan=OrderPlan("S", "SELL", 2, "LIMIT", Decimal("346")))
        journal.claim_send(self.db, s)
        journal.set_state(self.db, s, "ACKED", broker_order_no="000000111", expect=("UNKNOWN",))
        journal.set_meta(self.db, s, fill_price="346")
        journal.set_state(self.db, s, "FILLED", filled_qty=2)
        rows = journal.intents(self.db, "qqqm")
        self.assertEqual(sold_in_current_cycle(qqqm(), sc(), rows, now, cal), 1)
        line = qqqm().sell_status(10, Decimal("280"), sold_in_current_cycle(qqqm(), sc(), rows, now, cal))
        snap = MailCycleAndValueTests.snap(None)
        txt = build_report(qqqm(), rows, [], snap, now, 7, None, {"shares": 3}, None, None, sell_status=line)
        self.assertLess(txt.index("[평가]"), txt.index("[익절]"))
        self.assertIn("이번 사이클 익절 완료", txt)


class OrderHistoryRangeTests(unittest.TestCase):
    """주문내역 조회 기간: 시작일이 뉴욕 오늘보다 뒤면 키움이 오류를 내므로 오늘로 맞춘다 (2026-11-14 TQQQ dry-run 장애)."""
    class Resp:
        def __init__(self):
            self.body = {"return_code": "0", "result_list": []}

            class C:
                has_next = False
                next_key = None
            self.continuation = C()

    class Client:
        def __init__(self):
            self.bodies = []

        def iterate_pages(self, **kw):
            self.bodies.append(kw["body"])
            yield OrderHistoryRangeTests.Resp()

    def run_orders(self, history_start, ny_today=(2026, 11, 13, 15, 40)):
        import qt.core.broker as br
        io = br.KiwoomIO.__new__(br.KiwoomIO)
        io.client = self.Client()
        real = br.datetime

        class Fixed(real):
            @classmethod
            def now(cls, tz=None):
                return real(*ny_today, tzinfo=tz)
        st = qqqm()
        st.history_start = history_start
        try:
            br.datetime = Fixed
            io.orders(st)
        finally:
            br.datetime = real
        return io.client.bodies[0]

    def test_start_in_the_future_is_clamped_to_today(self):
        b = self.run_orders("20261114")
        self.assertEqual((b["strt_dt"], b["end_dt"]), ("20261113", "20261113"))

    def test_normal_range_is_unchanged(self):
        b = self.run_orders("20261101")
        self.assertEqual((b["strt_dt"], b["end_dt"]), ("20261101", "20261113"))
        self.assertLessEqual(b["strt_dt"], b["end_dt"])


class RunAtOptionTests(unittest.TestCase):
    def test_apply_at_sets_new_york_clock_and_validates(self):
        from qt.run import apply_at
        now = datetime(2026, 11, 13, 9, 47, 31, tzinfo=NY)
        self.assertEqual(apply_at(now, "15:35"), datetime(2026, 11, 13, 15, 35, tzinfo=NY))
        self.assertEqual(apply_at(now, "9:05"), datetime(2026, 11, 13, 9, 5, tzinfo=NY))
        for bad in ("", "1535", "25:00", "12:60", "ab:cd", None):
            with self.assertRaises(Blocked):
                apply_at(now, bad)

    def test_at_with_live_is_refused(self):
        import io as _io, json as _json, sys as _sys
        from contextlib import redirect_stdout
        from qt.run import main
        cfgp = Path(tempfile.mkdtemp()) / "c.json"
        cfgp.write_text(_json.dumps({"global": {}, "strategies": {"qqqm": {"enabled": True, "symbol": "QQQM"}}}))
        buf = _io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            main(["--config", str(cfgp), "--strategy", "qqqm", "--live", "--at", "15:35"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("AT_OPTION_IS_DRY_RUN_ONLY", buf.getvalue())


class PremiumRoundingTests(Base):
    def test_a_price_at_same_multiplier_as_premium_never_trips_the_check(self):
        """TQQQ: A = 호가 x 1.15 (센트 반올림), 호가 상한도 1.15 배라 예전에는 반올림 오차로 건너뛰어졌다."""
        from decimal import ROUND_HALF_UP
        from qt.core.safety import check_plan
        for cents in range(500, 20001, 7):
            ask = Decimal(cents) / 100
            a = (ask * Decimal("1.15")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            snap = FakeIO(ask=str(ask)).snapshot(qqqm(), sc())
            why = check_plan(OrderPlan("A", "BUY", 8, "LOC", a), snap, Decimal("1000000"),
                             {"max_order_notional_usd": "1000000"}, {"max_buy_premium": "1.15"})
            self.assertIsNone(why, f"ask={ask} a={a}")

    def test_price_clearly_above_premium_is_still_skipped(self):
        from qt.core.safety import check_plan
        snap = FakeIO(ask="57.54").snapshot(qqqm(), sc())
        too_high = (Decimal("57.54") * Decimal("1.16")).quantize(Decimal("0.01"))
        self.assertEqual(check_plan(OrderPlan("A", "BUY", 8, "LOC", too_high), snap, Decimal("1000000"),
                                    {"max_order_notional_usd": "1000000"}, {"max_buy_premium": "1.15"}),
                         "SKIPPED_PRICE_ABOVE_QUOTE_PREMIUM")


class SellInputsTests(Base):
    def test_status_uses_broker_holdings_when_ledger_lags(self):
        from qt.report import sell_inputs
        snap = MailCycleAndValueTests.snap(None, broker_qty=4, broker_avg_cost=Decimal("279.7875"))
        self.assertEqual(sell_inputs(snap, {"shares": 3, "avg_cost": Decimal("279.73")}), (4, Decimal("279.7875")))
        no_avg = MailCycleAndValueTests.snap(None, broker_qty=4, broker_avg_cost=None)
        self.assertEqual(sell_inputs(no_avg, {"shares": 3, "avg_cost": Decimal("279.73")}), (4, Decimal("279.73")))
        self.assertEqual(sell_inputs(None, {"shares": 3, "avg_cost": Decimal("279.73")}), (3, Decimal("279.73")))
        self.assertEqual(sell_inputs(None, None), (None, None))
        st = qqqm()
        line = st.sell_status(*sell_inputs(snap, {"shares": 3, "avg_cost": Decimal("279.73")}), 0)
        self.assertEqual(line.split(" · [청산]")[0], "[익절] 보유 4주 - 5주 미만이라 익절 주문 없음")


class CliTransportTests(Base):
    def setUp(self):
        super().setUp()
        self.cli = CliTransport("/x/kiwoomcli", "quant_bin", True)

    def cp(self, out="", code=0):
        return subprocess.CompletedProcess([], code, stdout=out, stderr="")

    def test_build_matches_kiwoom_help(self):
        a = self.cli.build(qqqm(), OrderPlan("A", "BUY", 1, "LOC", Decimal("310.64")))["argv"]
        self.assertEqual((a[a.index("--order-type") + 1], a[a.index("--price") + 1], a[a.index("--code") + 1],
                          a[a.index("--exchange") + 1]), ("loc", "310.64", "QQQM", "NASDAQ"))
        self.assertNotIn("--confirm", a)
        b = self.cli.build(qqqm(), OrderPlan("B", "BUY", 1, "LIMIT", Decimal("275.7")))["argv"]
        self.assertEqual((b[b.index("--order-type") + 1], b[b.index("--price") + 1]), ("limit", "275.70"))

    def test_refusals(self):
        with self.assertRaises(Blocked):
            CliTransport("x", "p", False).build(qqqm(), OrderPlan("A", "BUY", 1, "LOC", Decimal("1")))
        with self.assertRaises(Blocked):
            self.cli.build(qqqm(), OrderPlan("S", "SELL", 1, "LIMIT", Decimal("1")))

    def test_dry_run_preview_never_confirm(self):
        with mock.patch("subprocess.run", return_value=self.cp('{"preview":true}')) as m:
            rep = self.run_(tr=self.cli, live=False)
        self.assertEqual(rep["broker_orders_sent"], 0)
        self.assertTrue(m.called)
        for c in m.call_args_list:
            self.assertNotIn("--confirm", c.args[0])

    def test_live_confirm_once_per_order(self):
        ok = [self.cp(json.dumps({"return_code": 0, "ord_no": "000012345"})),
              self.cp(json.dumps({"return_code": 0, "ord_no": "000012346"}))]
        with mock.patch("subprocess.run", side_effect=ok) as m:
            rep = self.run_(tr=self.cli)
        self.assertEqual(m.call_count, 2)
        self.assertTrue(all(c.args[0].count("--confirm") == 1 for c in m.call_args_list))
        self.assertEqual({o["status"] for o in rep["orders"]}, {"ACKED"})


    def test_sell_build_preview_and_live_gate(self):
        sell = OrderPlan("S", "SELL", 1, "LIMIT", Decimal("345.91"))
        a = self.cli.build(qqqm(), sell, live=False)["argv"]                    # dry-run 미리보기는 sell_verified 없이도 가능
        self.assertEqual((a[3], a[a.index("--order-type") + 1], a[a.index("--price") + 1]), ("sell", "limit", "345.91"))
        with self.assertRaises(Blocked):
            self.cli.build(qqqm(), sell, live=True)                              # 실주문은 sell_verified 필요
        ok = CliTransport("/x/kiwoomcli", "quant_bin", True, sell_verified=True)
        self.assertEqual(ok.build(qqqm(), sell, live=True)["argv"][3], "sell")
        with self.assertRaises(Blocked):
            ok.build(qqqm(), OrderPlan("S", "SELL", 1, "LOC", Decimal("1")), live=True)   # 매도는 지정가만

    def test_sell_live_confirm_once(self):
        ok = CliTransport("/x/kiwoomcli", "quant_bin", True, sell_verified=True)
        resp = self.cp(json.dumps({"return_code": 0, "ord_no": "000012399"}))
        with mock.patch("subprocess.run", return_value=resp) as m:
            rep = self.run_(st=qqqm(5), io=FakeIO(qty=5), tr=ok, now=at(9, 31), sc_={**sc(5), "sell_enabled": True})
        self.assertEqual(m.call_count, 1)
        self.assertEqual(m.call_args.args[0].count("--confirm"), 1)
        self.assertIn("sell", m.call_args.args[0])
        self.assertEqual(rep["orders"][0]["status"], "ACKED")

    def test_timeout_and_garbage_no_retry(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 45)) as m:
            rep = self.run_(tr=self.cli)
        self.assertEqual((rep["status"], m.call_count), ("BLOCKED", 1))
        self.db = Path(self._td.name) / "k.sqlite3"
        with mock.patch("subprocess.run", return_value=self.cp("not json", 1)) as m2:
            rep2 = self.run_(tr=self.cli)
        self.assertEqual((rep2["status"], m2.call_count), ("BLOCKED", 1))


if __name__ == "__main__":
    unittest.main(verbosity=1)
