"""V270 테스트: 가짜 브로커/가짜 세션만 사용. 네트워크·실계좌·운영 DB 접근 없음."""
import json
import subprocess
import tempfile
from unittest import mock
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import runner_v270 as r

NY = ZoneInfo("America/New_York")
DAY = "20261111"


def at(h, m):
    return datetime(2026, 11, 11, h, m, tzinfo=NY)


class FakeSession:
    def info(self, ny, first):
        return {"is_session": True, "cycle_day": 1,
                "open": ny.replace(hour=9, minute=30, second=0, microsecond=0),
                "close": ny.replace(hour=16, minute=0, second=0, microsecond=0)}


class ClosedSession:
    def info(self, ny, first):
        return {"is_session": False, "cycle_day": 0}


class FakeIO:
    def __init__(self, qty=1, cash="1000", ask="282.40", open_orders=0, rows=None, date=DAY):
        self.qty, self.cash, self.ask, self.open_orders, self.rows, self.date = qty, cash, ask, open_orders, rows or [], date

    def snapshot(self):
        a = Decimal(self.ask)
        return r.Snapshot(self.qty, self.qty, None, self.open_orders, Decimal(self.cash), a, a - Decimal("0.02"),
                          self.date, self.date)

    def orders_today_and_before(self):
        return self.rows


class FakeClient:
    def __init__(self, response=None, exc=None):
        self.calls, self.response, self.exc = [], response, exc

    def request(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        if self.response is not None:
            return self.response
        return {"return_code": 0, "ord_no": "0000990%02d" % len(self.calls)}   # 호출마다 고유 번호


SPEC = {"verified": True,
        "buy": {"api_id": "ust_TEST", "path": "/api/us/ordr", "stex_tp": "ND", "trde_tp": {"LOC": "L1", "LIMIT": "L2"}}}


def cfg(spec=SPEC):
    c = r.load_config()
    c["first_live_date"] = "2026-11-11"
    c["order_spec"] = spec
    return c


ARM = "I_ACCEPT_REAL_ORDERS_" + DAY


class T(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = Path(self._td.name) / "j.sqlite3"

    def tearDown(self):
        self._td.cleanup()

    def run_live(self, client, io=None, now=None, c=None, arm=ARM):
        c = c or cfg()
        return r.run_once(c, self.db, FakeSession(), io or FakeIO(), now or at(15, 35), live=True,
                          transport=r.LiveTransport(client, c["order_spec"]), arm_env=arm)

    # ---- 가격
    def test_prices_match_original_audit(self):
        a, b = r.plan_prices(Decimal("276.73"), Decimal("282.40"), cfg())
        self.assertEqual((str(a), str(b)), ("310.64", "275.73"))

    # ---- 드라이런
    def test_dry_run_never_sends_and_shows_body(self):
        rep = r.run_once(cfg(), self.db, FakeSession(), FakeIO(), at(15, 35), live=False)
        self.assertEqual(rep["broker_orders_sent"], 0)
        a = [o for o in rep["orders"] if o["slot"] == "A"][0]
        self.assertEqual(a["status"], "DRY_RUN_NOT_SENT")
        self.assertEqual(a["request"]["body"]["ord_uv"], "310.64")
        self.assertEqual(r.intents(self.db), [])             # 저널에도 기록 안 함

    def test_unverified_spec_blocks_orders(self):
        rep = r.run_once(cfg({"verified": False}), self.db, FakeSession(), FakeIO(), at(15, 35), live=False)
        self.assertTrue(all(o["status"].startswith("BLOCKED_ORDER_SPEC") for o in rep["orders"]))

    # ---- 실전 arm
    def test_live_requires_arm_for_today(self):
        for bad in (None, "I_ACCEPT_REAL_ORDERS_20261110", "yes"):
            with self.assertRaises(r.Blocked):
                self.run_live(FakeClient(), arm=bad)

    def test_market_closed_no_action(self):
        rep = r.run_once(cfg(), self.db, ClosedSession(), FakeIO(), at(15, 35), live=False)
        self.assertEqual(rep["status"], "NO_ACTION")

    # ---- 단일 전송
    def test_live_sends_once_then_duplicate_blocked(self):
        cl = FakeClient()
        rep = self.run_live(cl, io=FakeIO(open_orders=0), now=at(15, 35))
        sent = [o for o in rep["orders"] if o["status"] == "ACKED"]
        self.assertEqual({o["slot"] for o in sent}, {"A", "B"})   # 15:35 에는 B(09:45~)·A(15:30~) 둘 다 대상
        self.assertEqual(len(cl.calls), 2)
        self.assertTrue(all(c["retry_on_auth_failure"] is False for c in cl.calls))
        # 재실행: 이미 오늘 A,B 존재 + 브로커 미체결 2건과 저널 일치 -> 추가 전송 없음
        rep2 = self.run_live(cl, io=FakeIO(open_orders=2), now=at(15, 36))
        self.assertEqual(len(cl.calls), 2)
        self.assertEqual(rep2["orders"], [])

    def test_exception_leaves_unknown_and_blocks_everything_after(self):
        cl = FakeClient(exc=TimeoutError("boom"))
        rep = self.run_live(cl)
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertEqual(len(cl.calls), 1)                      # 예외 후 같은 실행에서 재전송/다음 슬롯 전송 없음
        states = {i["slot"]: i["state"] for i in r.intents(self.db)}
        self.assertIn("UNKNOWN", states.values())
        cl2 = FakeClient()
        rep2 = self.run_live(cl2, now=at(15, 40))               # 다음 실행: 미해결 UNKNOWN 으로 차단
        self.assertEqual(rep2["status"], "BLOCKED")
        self.assertIn("UNRESOLVED_INTENT", rep2["reason"])
        self.assertEqual(cl2.calls, [])

    def test_explicit_reject_is_not_retried(self):
        cl = FakeClient(response={"return_code": 1234, "return_msg": "rejected"})
        rep = self.run_live(cl)
        self.assertEqual([o["status"] for o in rep["orders"]][0], "REJECTED")
        self.assertEqual(len(cl.calls), 2)                      # 슬롯당 1회씩만 (A/B 각 1회)
        rep2 = self.run_live(cl, now=at(15, 40))
        self.assertEqual(len(cl.calls), 2)

    def test_duplicate_broker_order_no_is_not_trusted(self):
        cl = FakeClient(response={"return_code": 0, "ord_no": "000055555"})   # 두 주문에 같은 번호
        rep = self.run_live(cl)
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertEqual(len(cl.calls), 2)
        self.assertIn("DUPLICATE_BROKER_ORDER_NO", str(rep["orders"]))

    def test_accepted_without_order_no_is_unknown(self):
        cl = FakeClient(response={"return_code": 0})
        rep = self.run_live(cl)
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertEqual(len(cl.calls), 1)

    # ---- 사전점검
    def test_broker_ledger_mismatch_blocks(self):
        cl = FakeClient()
        rep = self.run_live(cl, io=FakeIO(qty=2))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("QTY_MISMATCH", rep["reason"])
        self.assertEqual(cl.calls, [])

    def test_stale_quote_date_blocks(self):
        rep = self.run_live(FakeClient(), io=FakeIO(date="20261110"))
        self.assertEqual(rep["status"], "BLOCKED")

    def test_insufficient_cash_skips(self):
        cl = FakeClient()
        rep = self.run_live(cl, io=FakeIO(cash="100"))
        self.assertTrue(all(o["status"] == "SKIPPED_INSUFFICIENT_ORDERABLE_CASH" for o in rep["orders"]))
        self.assertEqual(cl.calls, [])

    def test_a_not_sent_before_1530_and_not_after_window(self):
        for t in (at(15, 29), at(15, 51)):
            rep = r.run_once(cfg(), self.db, FakeSession(), FakeIO(), t, live=False)
            self.assertNotIn("A", [o["slot"] for o in rep["orders"]])

    def test_no_new_orders_in_close_buffer(self):
        c = cfg(); c["a_end_ny"] = "16:00"
        rep = r.run_once(c, self.db, FakeSession(), FakeIO(), at(15, 57), live=False)
        self.assertEqual(rep["orders"], [])

    # ---- 대사/장부
    def test_fill_reconcile_updates_ledger(self):
        cl = FakeClient()
        self.run_live(cl, io=FakeIO(), now=at(15, 35))
        a = [i for i in r.intents(self.db) if i["slot"] == "A"][0]
        rows = [{"ord_dt": DAY, "ord_no": a["broker_order_no"], "stk_cd": "QQQM", "slby_tp_nm": "매수",
                 "ord_qty": "1", "cntr_qty": "1", "ord_remnq": "0", "cntr_uv": "283.10"}]
        io = FakeIO(qty=2, open_orders=1, rows=rows)           # B 는 여전히 미체결
        rep = self.run_live(cl, io=io, now=at(15, 45))
        self.assertEqual(rep["status"], "OK", rep)
        pos = r.ledger_position(self.db)
        self.assertEqual(pos["shares"], 2)
        self.assertEqual(pos["avg_cost"], ((Decimal("276.73") + Decimal("283.10")) / 2).quantize(Decimal("0.01")))

    def test_unknown_auto_linked_only_when_single_candidate(self):
        cl = FakeClient(exc=TimeoutError("x"))
        self.run_live(cl)
        unknown = [i for i in r.intents(self.db) if i["state"] == "UNKNOWN"][0]
        row = {"ord_dt": DAY, "ord_no": "000077777", "stk_cd": "QQQM", "slby_tp_nm": "매수",
               "ord_qty": "1", "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"}
        r.reconcile(self.db, FakeIO(rows=[row]), at(15, 40))
        after = [i for i in r.intents(self.db) if i["intent_key"] == unknown["intent_key"]][0]
        self.assertEqual((after["state"], after["broker_order_no"]), ("ACKED", "000077777"))

    def test_unknown_not_linked_when_ambiguous(self):
        cl = FakeClient(exc=TimeoutError("x"))
        self.run_live(cl)
        rows = [{"ord_dt": DAY, "ord_no": n, "stk_cd": "QQQM", "slby_tp_nm": "매수", "ord_qty": "1",
                 "cntr_qty": "0", "ord_remnq": "1", "cntr_uv": "0"} for n in ("000070001", "000070002")]
        r.reconcile(self.db, FakeIO(rows=rows), at(15, 40))
        self.assertIn("UNKNOWN", [i["state"] for i in r.intents(self.db)])

    def test_cycle_auto_rollover(self):
        got = [r.cycle_position(n) for n in (1, 40, 41, 80, 81)]
        self.assertEqual(got, [(1, 1), (1, 40), (2, 1), (2, 40), (3, 1)])
        with self.assertRaises(r.Blocked):
            r.cycle_position(0)

    def test_claim_is_atomic_single_use(self):
        r.setup(self.db)
        key = r.reserve(self.db, trading_day=DAY, slot="A", side="BUY", qty=1)
        self.assertTrue(r.claim_send(self.db, key))
        self.assertFalse(r.claim_send(self.db, key))


class CliTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = Path(self._td.name) / "j.sqlite3"
        self.cli = r.CliTransport("/x/kiwoomcli", "quant_bin", SPEC)

    def tearDown(self):
        self._td.cleanup()

    def cp(self, out="", code=0):
        return subprocess.CompletedProcess([], code, stdout=out, stderr="")

    def test_build_argv_matches_kiwoom_help(self):
        a = self.cli.build("BUY", "LOC", 1, "310.64")["argv"]
        self.assertEqual(a[a.index("--order-type") + 1], "loc")
        self.assertEqual(a[a.index("--price") + 1], "310.64")
        self.assertEqual(a[a.index("--exchange") + 1], "NASDAQ")
        self.assertNotIn("--confirm", a)
        b = self.cli.build("BUY", "LIMIT", 1, "275.7")["argv"]
        self.assertEqual((b[b.index("--order-type") + 1], b[b.index("--price") + 1]), ("limit", "275.70"))

    def test_unverified_or_sell_refused(self):
        with self.assertRaises(r.Blocked):
            r.CliTransport("x", "p", {"verified": False}).build("BUY", "LOC", 1, "1")
        with self.assertRaises(r.Blocked):
            self.cli.build("SELL", "LIMIT", 1, "1")

    def test_dry_run_preview_has_no_confirm(self):
        with mock.patch("subprocess.run", return_value=self.cp('{"preview":true}')) as m:
            rep = r.run_once(cfg(), self.db, FakeSession(), FakeIO(), at(15, 35), live=False, transport=self.cli)
        self.assertEqual(rep["broker_orders_sent"], 0)
        self.assertTrue(m.called)
        for c in m.call_args_list:
            self.assertNotIn("--confirm", c.args[0])

    def test_live_send_adds_confirm_once_per_slot(self):
        ok = [self.cp(json.dumps({"return_code": 0, "ord_no": "000012345"})),
              self.cp(json.dumps({"return_code": 0, "ord_no": "000012346"}))]
        with mock.patch("subprocess.run", side_effect=ok) as m:
            rep = r.run_once(cfg(), self.db, FakeSession(), FakeIO(), at(15, 35), live=True,
                             transport=self.cli, arm_env=ARM)
        self.assertEqual(m.call_count, 2)
        for c in m.call_args_list:
            self.assertEqual(c.args[0].count("--confirm"), 1)
        self.assertEqual({o["status"] for o in rep["orders"]}, {"ACKED"})

    def test_timeout_and_garbage_leave_unknown_no_retry(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 45)) as m:
            rep = r.run_once(cfg(), self.db, FakeSession(), FakeIO(), at(15, 35), live=True,
                             transport=self.cli, arm_env=ARM)
        self.assertEqual((rep["status"], m.call_count), ("BLOCKED", 1))
        db2 = Path(self._td.name) / "k.sqlite3"
        with mock.patch("subprocess.run", return_value=self.cp("not json", 1)) as m2:
            rep2 = r.run_once(cfg(), db2, FakeSession(), FakeIO(), at(15, 35), live=True,
                              transport=self.cli, arm_env=ARM)
        self.assertEqual((rep2["status"], m2.call_count), ("BLOCKED", 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
