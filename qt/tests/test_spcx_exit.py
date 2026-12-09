"""SPCX 전량 청산: 폐장 30분 전 EMA20>EMA60 이고 현재가<EMA20 -> 미체결 전부 취소 -> 취소 확인 -> 전량 매도. 회차는 그대로."""
import unittest
from unittest import mock

from qt.core import journal
from qt.core.common import Blocked
from qt.core.engine import filled_sells_in_cycle, run_strategy
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeSession, FakeTransport, at, sc
from qt.tests.test_schd_exit import DOWN, UP
from decimal import Decimal


class TIO(FakeIO):
    def __init__(self, closes, **kw):
        super().__init__(**kw)
        self.closes = closes

    def trend(self, strategy):
        return {"previous_close": self.closes[-1][1], "closes": self.closes}


class CTransport(FakeTransport):
    """취소 주문을 받으면 키움 미체결 수/매도가능수량이 줄어든다(실제 브로커 흉내)."""
    def __init__(self, io, verified_cancel=True, effective=True, **kw):
        super().__init__(**kw)
        self.io, self.verified_cancel, self.effective = io, verified_cancel, effective
        self.cancels = []

    def build_cancel(self, strategy, order_no, live=True):
        if live and not self.verified_cancel:
            raise Blocked("CANCEL_CLI_NOT_VERIFIED_BY_USER")
        return {"cancel": order_no}

    def send(self, req):
        if "cancel" in req:
            self.cancels.append(req["cancel"])
            if self.effective:
                self.io.open_orders -= 1
                if self.io.open_orders == 0:
                    self.io.sellable = None                       # 모든 매도 주문이 풀려 전량 매도 가능
            return {"return_code": 0, "ord_no": "000099%02d" % len(self.cancels)}
        return super().send(req)


def hist(no, side, qty):
    return {"ord_dt": "20261111", "ord_no": no, "stk_cd": "SPCX", "ord_qty": str(qty), "cntr_qty": "0", "ord_remnq": str(qty),
            "slby_tp_nm": "매도" if side == "SELL" else "매수", "cntr_uv": "0"}


class SpcxExit(Base):
    def cfg(self, **extra):
        return {**sc(10), "symbol": "SPCX", "cycle_len": 20, "sell_enabled": True,
                "initial_position": {"shares": 10, "avg_cost": "120.00"}, **extra}

    def seed(self, slot, side, qty, price, no):
        journal.initialize(self.db)
        plan = OrderPlan(slot, side, qty, "LIMIT", Decimal(price), "")
        k = journal.reserve(self.db, strategy_id="spcx_qld", symbol="SPCX", trading_day="20261111", plan=plan)
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no=no, expect=("UNKNOWN",))
        return k

    def setup_orders(self, closes=UP, ask="45.00"):
        self.k_s = self.seed("S", "SELL", 2, "156.00", "000000101")
        self.k_b = self.seed("B", "BUY", 1, "119.00", "000000102")
        io = TIO(closes, qty=10, ask=ask, last=ask, avg="120.00", open_orders=2, sellable=8,
                 rows=[hist("000000101", "SELL", 2), hist("000000102", "BUY", 1)], cash="5000")
        return io

    def go(self, io, tr, live=True, now=None, cfg=None):
        c = cfg or self.cfg()
        st = load_strategy("spcx_qld", c)
        return run_strategy(st, c, G, self.db, FakeSession(2), io, now or at(15, 35), live=live, transport=tr,
                            arm_token=ARM if live else None)

    def states(self):
        return {it["slot"]: it["state"] for it in journal.intents(self.db, "spcx_qld")}

    def test_cancels_all_then_sells_half(self):
        io = self.setup_orders()
        tr = CTransport(io)
        rep = self.go(io, tr)
        self.assertEqual(sorted(tr.cancels), ["000000101", "000000102"])
        self.assertEqual(self.states(), {"S": "CANCELLED", "B": "CANCELLED", "X": "ACKED"})
        sells = [c for c in tr.calls if c.get("slot") == "X"]
        self.assertEqual(len(sells), 1)
        x = [o for o in rep["orders"] if o.get("slot") == "X"][0]
        self.assertEqual((x["qty"], x["price"]), (5, "43.63"))      # [2026-12-09] 보유 10주의 50%
        self.assertEqual(rep["broker_orders_sent"], 3)                       # 취소 2 + 매도 1
        self.assertEqual([o["status"] for o in rep["orders"] if "cancel_slot" in o], ["CANCEL_SENT", "CANCEL_SENT"])

    def test_dry_run_only_previews(self):
        io = self.setup_orders()
        tr = CTransport(io)
        rep = self.go(io, tr, live=False)
        self.assertEqual((tr.cancels, rep["broker_orders_sent"]), ([], 0))
        self.assertEqual(self.states(), {"S": "ACKED", "B": "ACKED"})
        self.assertEqual(sorted(o["status"] for o in rep["orders"] if "cancel_slot" in o), ["DRY_RUN_CANCEL_NOT_SENT"] * 2)

    def test_cancel_not_verified_blocks_everything(self):
        io = self.setup_orders()
        tr = CTransport(io, verified_cancel=False)
        rep = self.go(io, tr)
        self.assertEqual((rep["status"], rep["reason"]), ("BLOCKED", "CANCEL_CLI_NOT_VERIFIED_BY_USER"))
        self.assertEqual((tr.cancels, tr.calls), ([], []))
        self.assertEqual(self.states(), {"S": "ACKED", "B": "ACKED"})

    def test_sell_disabled_in_config_sends_nothing(self):
        io = self.setup_orders()
        tr = CTransport(io)
        rep = self.go(io, tr, cfg={**self.cfg(), "sell_enabled": False})
        self.assertEqual((tr.cancels, tr.calls, rep["broker_orders_sent"]), ([], [], 0))
        self.assertEqual(rep["signals"][0]["cancel"], "NOT_SENT_SELL_DISABLED_IN_CONFIG")

    def test_cancel_not_confirmed_blocks_and_keeps_journal(self):
        io = self.setup_orders()
        tr = CTransport(io, effective=False)
        with mock.patch("qt.core.engine._time.sleep"):
            rep = self.go(io, tr)
        self.assertEqual((rep["status"], rep["reason"]), ("BLOCKED", "CANCEL_NOT_CONFIRMED_MANUAL_CHECK_REQUIRED"))
        self.assertEqual(self.states(), {"S": "ACKED", "B": "ACKED"})
        self.assertEqual([c for c in tr.calls if c.get("slot") == "X"], [])

    def test_not_triggered_leaves_orders(self):
        io = self.setup_orders(ask="52.00")                                  # 현재가 > EMA20
        tr = CTransport(io)
        rep = self.go(io, tr)
        self.assertEqual(tr.cancels, [])
        self.assertEqual({k: v for k, v in self.states().items() if k in "SB"}, {"S": "ACKED", "B": "ACKED"})
        self.assertEqual([o for o in rep["orders"] if o.get("slot") == "X"], [])

    def test_ema20_below_ema60_does_not_trigger(self):
        io = self.setup_orders(closes=DOWN, ask="40.00")
        tr = CTransport(io)
        self.go(io, tr)
        self.assertEqual(tr.cancels, [])

    def test_triggered_without_shares_buys_nothing(self):
        c = {**self.cfg(), "initial_position": {"shares": 0, "avg_cost": "0"}}
        io = TIO(UP, qty=0, ask="45.00", last="45.00", cash="5000")
        rep = self.go(io, CTransport(io), cfg=c, live=False)
        self.assertEqual([o for o in rep["orders"] if o.get("slot") in ("A", "X")], [])   # 청산 조건이 맞는 날은 A 도 없음

    def test_exit_disabled_param(self):
        io = self.setup_orders()
        tr = CTransport(io)
        c = self.cfg(); c["params"] = {**c["params"], "exit_enabled": False}
        self.go(io, tr, cfg=c)
        self.assertEqual(tr.cancels, [])

    def test_exit_sell_does_not_use_up_the_cycle_take_profit(self):
        rows = [{"side": "SELL", "filled_qty": 10, "trading_day": "20261111", "slot": "X"}]
        self.assertEqual(filled_sells_in_cycle(rows, "2026-11-05", 1, 20, FakeSession(2)), 0)
        rows[0]["slot"] = "S"
        self.assertEqual(filled_sells_in_cycle(rows, "2026-11-05", 1, 20, FakeSession(2)), 1)

    def test_normal_day_take_profit_still_works(self):
        io = TIO(UP, qty=10, ask="52.00", last="52.00", avg="120.00", cash="5000")
        rep = self.go(io, FakeTransport(), live=False, now=at(10, 0))
        s = [o for o in rep["orders"] if o.get("slot") == "S"]
        self.assertEqual((s[0]["qty"], s[0]["price"]), (2, "156.00"))        # 평단 120 x 1.30, 10주의 20% (그대로)


if __name__ == "__main__":
    unittest.main()
