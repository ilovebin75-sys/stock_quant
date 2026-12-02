"""soxl_qld 손절: 매수 체결일 저가·전일 저가 중 낮은 값 아래로 현재가가 내려가면 미체결 전부 취소 + 전량 매도, 그날 0회차, 다음 거래일 1회차."""
import unittest
from datetime import datetime
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from qt.core import journal
from qt.core.engine import run_strategy
from qt.core.types import Ctx, OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeSession, FakeTransport, at, sc

NY = ZoneInfo("America/New_York")
LOWS = {"20261105": D("40.00"), "20261106": D("38.00"), "20261109": D("36.50"), "20261110": D("37.00")}


def cfg(**params):
    return {**sc(0, **params), "symbol": "SOXL", "cycle_len": 20, "sell_enabled": True,
            "initial_position": {"shares": 0, "avg_cost": "0"}}


def strat(cycle_len=20, **params):
    return load_strategy("soxl_qld", {**cfg(order_budget_krw="250000", **params), "cycle_len": cycle_len})


def row(slot, side, day, filled=0, state="FILLED"):
    return {"slot": slot, "side": side, "trading_day": day, "filled_qty": filled, "state": state}


def ctx(rows, shares=3, last="35.00", bid="34.98", ask="35.02", trend=True, existing=(), day=11, h=11, m=0):
    c = Ctx(now_ny=at(h, m, day), session_open=at(9, 30, day), session_close=at(16, 0, day), cycle_no=1, cycle_day=3, shares=shares,
            avg_cost=D("40.00"), ask=D(ask), bid=D(bid), last_price=D(last) if last else None,
            existing_slots_today=set(existing), history_rows=rows)
    if trend:
        c.trend = {"lows": LOWS}
    return c


DAYS = ["20261105", "20261106", "20261109", "20261110", "20261111", "20261112", "20261113"]


class Sess:
    def next_session(self, d):
        return {"20261110": "2026-11-11", "20261111": "2026-11-12"}[d]

    def info(self, ny, start):
        d, st = ny.strftime("%Y%m%d"), start.replace("-", "")
        if d not in DAYS or st not in DAYS or d < st:
            raise ValueError("x")
        return {"is_session": True, "n_sessions": DAYS.index(d) - DAYS.index(st) + 1}


class StopRule(unittest.TestCase):
    def test_stop_price_is_min_of_buy_day_and_prior_day(self):
        s = strat()
        rows = [row("A", "BUY", "20261110", 3)]
        self.assertEqual(s.stop_price(ctx(rows)), D("36.50"))          # min(11/10 저가 37.00, 11/9 저가 36.50)
        rows = [row("A", "BUY", "20261109", 3)]
        self.assertEqual(s.stop_price(ctx(rows)), D("36.50"))          # min(36.50, 11/6 저가 38.00)

    def test_first_buy_of_cycle_sets_stop_and_later_buys_do_not_change_it(self):
        s = strat()
        s.cycle_start("2026-11-05", [], at(11, 0), Sess())             # 사이클 길이 20: 전부 같은 사이클
        rows = [row("A", "BUY", "20261106", 3), row("B", "BUY", "20261110", 1)]
        self.assertEqual(s._buy_day(rows), "20261106")
        self.assertEqual(s.stop_price(ctx(rows)), D("38.00"))          # 11/6 저가 38, 전일(11/5) 저가 40 중 낮은 값

    def test_new_cycle_first_buy_replaces_stop(self):
        s = strat(cycle_len=2)
        s.cycle_start("2026-11-05", [], at(11, 0, 12), Sess())         # 사이클: (11/5,11/6) (11/9,11/10) (11/11,11/12)
        rows = [row("A", "BUY", "20261105", 3), row("B", "BUY", "20261106", 1)]
        self.assertEqual(s._buy_day(rows), "20261105")
        rows += [row("A", "BUY", "20261110", 2)]                       # 2번째 사이클의 첫 매수
        self.assertEqual(s._buy_day(rows), "20261110")
        rows += [row("B", "BUY", "20261111", 1)]                       # 3번째 사이클 시작 후 첫 매수 체결 전까지는 이전 손절가 유지, 체결되면 교체
        self.assertEqual(s._buy_day(rows), "20261111")
        self.assertEqual(s._buy_day(rows[:3]), "20261110")

    def test_trigger_below_stop_only(self):
        s = strat()
        rows = [row("A", "BUY", "20261110", 3)]
        self.assertFalse(s.stop_check(ctx(rows, last="36.50"))["trigger"])      # 같으면 손절 아님
        self.assertTrue(s.stop_check(ctx(rows, last="36.49"))["trigger"])

    def test_plan_cancel_and_sell_all(self):
        s = strat()
        rows = [row("A", "BUY", "20261110", 3)]
        c = ctx(rows, last="35.00", bid="34.98", shares=3)
        self.assertTrue(s.wants_cancel_all(c))
        plans = s.plan_orders(c)
        self.assertEqual([(p.slot, p.side, p.qty, p.order_type, p.price) for p in plans], [("L", "SELL", 3, "LIMIT", D("33.93"))])

    def test_no_stop_on_buy_day_or_without_position(self):
        s = strat()
        rows = [row("A", "BUY", "20261111", 3)]
        self.assertFalse(s._stop_possible(ctx(rows)))                  # 매수 당일엔 손절 안 봄
        self.assertFalse(s._stop_possible(ctx([row("A", "BUY", "20261110", 3)], shares=0)))
        self.assertFalse(s._stop_possible(ctx([row("A", "BUY", "20261110", 0, "CANCELLED")])))   # 체결 없는 매수

    def test_disabled(self):
        s = strat(stop_loss_enabled=False)
        rows = [row("A", "BUY", "20261110", 3)]
        self.assertFalse(s.wants_cancel_all(ctx(rows, last="30.00")))
        self.assertEqual(s.cycle_start("2026-11-05", [row("L", "SELL", "20261110", 3)], at(11, 0), Sess()), "2026-11-05")

    def test_stop_day_has_no_orders_and_next_day_is_cycle_1(self):
        s = strat()
        rows = [row("A", "BUY", "20261110", 3), row("L", "SELL", "20261111", 3, "ACKED")]
        self.assertEqual(s.plan_orders(ctx(rows, existing=("L",), last="30.00")), [])
        self.assertFalse(s.wants_cancel_all(ctx(rows, existing=("L",), last="30.00")))
        r2 = [row("A", "BUY", "20261110", 3), row("L", "SELL", "20261111", 3)]
        ny = at(11, 0, 11)
        self.assertEqual(s.cycle_start("2026-11-05", r2, ny, Sess()), "2026-11-11")          # 손절한 날 = 오늘 -> 오늘이 0회차(시작일=오늘)
        ny2 = at(11, 0, 12)
        r2[1]["trading_day"] = "20261111"
        self.assertEqual(s.cycle_start("2026-11-05", r2, ny2, Sess()), "2026-11-12")         # 다음 거래일 = 1회차

    def test_after_stop_old_buys_do_not_define_stop(self):
        s = strat()
        rows = [row("A", "BUY", "20261109", 3), row("L", "SELL", "20261110", 3)]
        self.assertIsNone(s._buy_day(rows))
        rows.append(row("A", "BUY", "20261111", 2))
        self.assertEqual(s._buy_day(rows), "20261111")

    def test_not_triggered_when_lows_missing(self):
        s = strat()
        rows = [row("A", "BUY", "20261108", 3)]                        # 저가 데이터에 없는 날짜
        self.assertIsNone(s.stop_check(ctx(rows)))
        self.assertFalse(s.wants_cancel_all(ctx(rows, last="1.00")))


class TIO(FakeIO):
    def trend(self, strategy):
        return {"lows": LOWS, "previous_close": D("37"), "closes": []}


class StopEngine(Base):
    def seed_fill(self, slot, day, qty, price):
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="soxl_qld", symbol="SOXL", trading_day=day,
                            plan=OrderPlan(slot, "BUY", qty, "LOC", D(price), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="00000%s" % day[-3:], expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price=price)
        journal.set_state(self.db, k, "FILLED", filled_qty=qty, expect=("ACKED",))

    def test_engine_dry_run_stop_sells_all(self):
        c = cfg(order_budget_krw="250000")
        st = load_strategy("soxl_qld", c)
        self.seed_fill("A", "20261110", 3, "37.00")
        io = TIO(qty=3, ask="35.02", last="35.00", avg="37.00", cash="5000",
                 rows=[{"ord_dt": "20261110", "ord_no": "00000110", "stk_cd": "SOXL", "ord_qty": "3", "cntr_qty": "3", "cntr_uv": "37.00"}])
        rep = run_strategy(st, c, G, self.db, FakeSession(3), io, at(11, 0, 11), live=False, transport=FakeTransport(), arm_token=None)
        self.assertEqual(rep["status"], "OK", rep)
        sells = [o for o in rep["orders"] if o.get("slot") == "L"]
        self.assertEqual(len(sells), 1, rep)
        self.assertEqual((sells[0]["qty"], sells[0]["status"]), (3, "DRY_RUN_NOT_SENT"))
        self.assertTrue(any(s.get("signal") == "SOXL_STOP_TRIGGERED" for s in rep["signals"]), rep["signals"])

    def test_engine_dry_run_cancels_open_orders_first(self):
        c = cfg(order_budget_krw="250000")
        st = load_strategy("soxl_qld", c)
        self.seed_fill("A", "20261110", 3, "37.00")
        k = journal.reserve(self.db, strategy_id="soxl_qld", symbol="SOXL", trading_day="20261111",
                            plan=OrderPlan("B", "BUY", 1, "LIMIT", D("36.00"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="00000777", expect=("UNKNOWN",))
        io = TIO(qty=3, ask="35.02", last="35.00", avg="37.00", cash="5000", open_orders=1,
                 rows=[{"ord_dt": "20261110", "ord_no": "00000110", "stk_cd": "SOXL", "ord_qty": "3", "cntr_qty": "3", "cntr_uv": "37.00"},
                       {"ord_dt": "20261111", "ord_no": "00000777", "stk_cd": "SOXL", "ord_qty": "1", "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"}])
        tr = FakeTransport()
        tr.build_cancel = lambda strategy, no, live=True: {"cancel": no}
        rep = run_strategy(st, c, G, self.db, FakeSession(3), io, at(11, 0, 11), live=False, transport=tr, arm_token=None)
        self.assertTrue(any(o.get("status") == "DRY_RUN_CANCEL_NOT_SENT" for o in rep["orders"]), rep["orders"])

    def test_engine_no_stop_above(self):
        c = cfg(order_budget_krw="250000")
        st = load_strategy("soxl_qld", c)
        self.seed_fill("A", "20261110", 3, "37.00")
        io = TIO(qty=3, ask="38.02", last="38.00", avg="37.00", cash="5000",
                 rows=[{"ord_dt": "20261110", "ord_no": "00000110", "stk_cd": "SOXL", "ord_qty": "3", "cntr_qty": "3", "cntr_uv": "37.00"}])
        rep = run_strategy(st, c, G, self.db, FakeSession(3), io, at(11, 0, 11), live=False, transport=FakeTransport(), arm_token=None)
        self.assertFalse([o for o in rep["orders"] if o.get("slot") == "L"], rep)


if __name__ == "__main__":
    unittest.main()
