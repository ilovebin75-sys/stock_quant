import json
import unittest
from unittest import mock

from qt.core import broker
from qt.core.broker import KiwoomIO
from qt.core.common import Blocked


class R:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def ok(rows=None):
    return R(0, json.dumps({"return_code": "0", "result_list": rows or []}))


def make():
    io = KiwoomIO.__new__(KiwoomIO)
    io.exe, io.profile = "kiwoomcli", "p"
    io.sleeps = []
    io._sleep = lambda x: io.sleeps.append(x)
    t = [100.0]
    io._clock = lambda: t[0]
    io._t = t
    KiwoomIO._last_call = 0.0
    return io


class TestCliRetry(unittest.TestCase):
    def run_cli(self, io, seq, **kw):
        with mock.patch.object(broker.subprocess, "run", side_effect=seq) as m:
            try:
                return io._cli("accounts", "balance", **kw), m.call_count
            except Blocked as e:
                return str(e), m.call_count

    def test_success_no_retry(self):
        io = make()
        r, n = self.run_cli(io, [ok([{"a": 1}])])
        self.assertEqual(n, 1)
        self.assertEqual(r["result_list"], [{"a": 1}])

    def test_retry_on_429_then_success(self):
        io = make()
        r, n = self.run_cli(io, [R(1, "", "HTTP 429 Too Many Requests"), R(1, "", "429"), ok()])
        self.assertEqual(n, 3)
        self.assertEqual(r["return_code"], "0")
        self.assertIn(0.5, io.sleeps)
        self.assertIn(1.5, io.sleeps)

    def test_retry_on_connection_reset_104(self):
        io = make()
        r, n = self.run_cli(io, [R(1, "", "Connection reset by peer (104)"), ok()])
        self.assertEqual(n, 2)

    def test_gives_up_after_three_retries(self):
        io = make()
        r, n = self.run_cli(io, [R(1, "", "429")] * 10)
        self.assertEqual(n, 4)
        self.assertEqual(r, "CLI_FAILED_accounts_balance")

    def test_non_transient_failure_not_retried(self):
        io = make()
        r, n = self.run_cli(io, [R(1, "", "invalid argument")])
        self.assertEqual(n, 1)
        self.assertEqual(r, "CLI_FAILED_accounts_balance")

    def test_bad_return_code_with_429_text_retried(self):
        io = make()
        bad = R(0, json.dumps({"return_code": "5", "return_msg": "429 요청 한도 초과"}))
        r, n = self.run_cli(io, [bad, ok()])
        self.assertEqual(n, 2)
        self.assertEqual(r["return_code"], "0")

    def test_bad_return_code_other_not_retried(self):
        io = make()
        bad = R(0, json.dumps({"return_code": "1", "return_msg": "잔고 없음"}))
        r, n = self.run_cli(io, [bad])
        self.assertEqual(n, 1)
        self.assertEqual(r, "CLI_BAD_RETURN_CODE_accounts_balance")

    def test_unparseable_not_retried(self):
        io = make()
        r, n = self.run_cli(io, [R(0, "not json")])
        self.assertEqual(n, 1)
        self.assertEqual(r, "CLI_UNPARSEABLE_accounts_balance")

    def test_throttle_waits_min_gap(self):
        io = make()
        self.run_cli(io, [ok()])
        io._t[0] += 0.05                       # 직전 호출 0.05초 뒤
        self.run_cli(io, [ok()])
        self.assertTrue(any(abs(s - 0.17) < 1e-6 for s in io.sleeps), io.sleeps)

    def test_no_wait_when_gap_enough(self):
        io = make()
        self.run_cli(io, [ok()])
        io._t[0] += 1.0
        io.sleeps.clear()
        self.run_cli(io, [ok()])
        self.assertEqual(io.sleeps, [])

    def test_confirmed_empty_open_orders_still_works(self):
        io = make()
        with mock.patch.object(broker, "is_confirmed_empty_open_orders", return_value=True):
            r, n = self.run_cli(io, [R(1, "", "empty")], allow_empty_open_orders=True)
        self.assertEqual(n, 1)
        self.assertEqual(r["result_list"], [])


if __name__ == "__main__":
    unittest.main()
