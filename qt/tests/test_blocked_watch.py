"""[2026-12-08] 같은 전략이 연속 BLOCKED 면 알림. 장 밖 실행은 세지도 지우지도 않고, 풀리면 기록을 지운다."""
import tempfile
import unittest
from pathlib import Path

from qt.core import blocked_watch as bw


def rep(sid, status="BLOCKED", reason="X"):
    return {"strategy": sid, "status": status, "reason": reason}


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "blocked_streak.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_alert_only_on_third_consecutive(self):
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])
        a = bw.update(self.path, [rep("qld", reason="UNRESOLVED_INTENT")])
        self.assertEqual([(s, n) for s, n, _ in a], [("qld", 3)])
        self.assertIn("UNRESOLVED_INTENT", a[0][2])

    def test_no_repeat_after_marked(self):
        for _ in range(3):
            a = bw.update(self.path, [rep("qld")])
        bw.mark_alerted(self.path, [s for s, _, _ in a])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])

    def test_repeats_if_send_failed(self):                       # mark_alerted 를 못 불렀으면(발송 실패) 다음 실행에 다시 알린다
        for _ in range(3):
            bw.update(self.path, [rep("qld")])
        self.assertEqual([s for s, _, _ in bw.update(self.path, [rep("qld")])], ["qld"])

    def test_transient_single_block_never_alerts(self):          # 429 처럼 한 번 나고 풀리는 오류
        bw.update(self.path, [rep("spcx_qld", reason="UNEXPECTED_HTTPRequestError: 429")])
        bw.update(self.path, [rep("spcx_qld", "OK", "")])
        bw.update(self.path, [rep("spcx_qld")])
        self.assertEqual(bw.update(self.path, [rep("spcx_qld", "NO_ACTION", "NO_SIGNAL")]), [])

    def test_ok_resets_streak(self):
        bw.update(self.path, [rep("qld")]); bw.update(self.path, [rep("qld")])
        bw.update(self.path, [rep("qld", "OK", "")])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])

    def test_outside_session_is_neutral(self):
        bw.update(self.path, [rep("qld")]); bw.update(self.path, [rep("qld")])
        bw.update(self.path, [rep("qld", "NO_ACTION", "OUTSIDE_REGULAR_SESSION")])
        bw.update(self.path, [rep("qld", "NO_ACTION", "US_MARKET_CLOSED")])
        self.assertEqual([s for s, _, _ in bw.update(self.path, [rep("qld")])], ["qld"])      # 세던 횟수가 이어진다 (3번째)

    def test_overnight_stuck_alerts_once(self):
        for _ in range(3):
            a = bw.update(self.path, [rep("qld")])
        bw.mark_alerted(self.path, [s for s, _, _ in a])
        for _ in range(50):                                                                    # 장 마감 뒤 밤새 장 밖 실행
            bw.update(self.path, [rep("qld", "NO_ACTION", "OUTSIDE_REGULAR_SESSION")])
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])                              # 다음 날 또 멈춰 있어도 재알림 없음(이미 알림)

    def test_strategies_independent_and_aux_reports_ignored(self):
        reps = [rep("qld"), rep("tqqq_qld", "OK", ""), {"strategy": "_sweep", "status": "OK"}]
        for _ in range(2):
            bw.update(self.path, reps)
        a = bw.update(self.path, reps)
        self.assertEqual([s for s, _, _ in a], ["qld"])

    def test_global_block_without_strategy_name(self):
        for _ in range(3):
            a = bw.update(self.path, [{"status": "BLOCKED", "reason": "KILL_SWITCH_STOP_FILE_PRESENT"}])
        self.assertEqual([s for s, _, _ in a], ["_global"])

    def test_disabled_strategy_record_dropped(self):
        bw.update(self.path, [rep("qld"), rep("tsla_pro")])
        bw.update(self.path, [rep("qld")])
        self.assertNotIn("tsla_pro", bw._load(self.path))

    def test_corrupt_file_does_not_crash(self):
        self.path.write_text("{ not json", encoding="utf-8")
        self.assertEqual(bw.update(self.path, [rep("qld")]), [])

    def test_format_alert_has_account_strategy_and_count(self):
        txt = bw.format_alert("k2계좌", [("qld", 3, "UNRESOLVED_INTENT_qld:20261207:S")])
        self.assertIn("k2계좌", txt); self.assertIn("qld", txt); self.assertIn("3회", txt); self.assertIn("15분", txt)


if __name__ == "__main__":
    unittest.main()
