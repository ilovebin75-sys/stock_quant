import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from qt import mail_report, notify_telegram as tg

CFG = {"token": "123:SECRETTOKEN", "chat_id": "42"}


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok_opener(log):
    def op(req, timeout=None):
        log.append((req.full_url, json.loads(req.data.decode())))
        return Resp(json.dumps({"ok": True, "result": []}).encode())
    return op


class T(unittest.TestCase):
    def test_split_short_is_single(self):
        self.assertEqual(tg.split_text("a\nb"), ["a\nb"])

    def test_split_long_respects_limit_and_loses_nothing(self):
        text = "\n".join("줄%03d " % i + "x" * 90 for i in range(200))
        parts = tg.split_text(text, 1000)
        self.assertTrue(all(len(p) <= 1000 for p in parts))
        self.assertEqual("\n".join(parts), text)

    def test_split_single_huge_line(self):
        parts = tg.split_text("y" * 2500, 1000)
        self.assertEqual([len(p) for p in parts], [1000, 1000, 500])

    def test_send_single_and_multi(self):
        log = []
        self.assertEqual(tg.send(CFG, "hello", opener=ok_opener(log)), 1)
        self.assertEqual(log[0][1]["text"], "hello")
        self.assertEqual(log[0][1]["chat_id"], "42")
        log.clear()
        big = "\n".join("z" * 100 for _ in range(100))
        n = tg.send(CFG, big, opener=ok_opener(log))
        self.assertGreater(n, 1)
        self.assertTrue(log[0][1]["text"].startswith("(1/%d)" % n))

    def test_http_error_does_not_leak_token(self):
        def bad(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "x", {}, None)
        with self.assertRaises(RuntimeError) as cm:
            tg.send(CFG, "hi", opener=bad)
        self.assertNotIn("SECRETTOKEN", str(cm.exception))
        self.assertIn("401", str(cm.exception))

    def test_network_error_does_not_leak_token(self):
        def bad(req, timeout=None):
            raise OSError("cannot reach " + req.full_url)
        with self.assertRaises(RuntimeError) as cm:
            tg.send(CFG, "hi", opener=bad)
        self.assertNotIn("SECRETTOKEN", str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)

    def test_not_ok_body(self):
        def op(req, timeout=None):
            return Resp(json.dumps({"ok": False}).encode())
        with self.assertRaises(RuntimeError):
            tg.send(CFG, "hi", opener=op)

    def test_find_chat_id_uses_latest_private_chat(self):
        upd = {"ok": True, "result": [
            {"message": {"chat": {"id": 1, "type": "group"}}},
            {"message": {"chat": {"id": 777, "type": "private"}}}]}
        op = lambda req, timeout=None: Resp(json.dumps(upd).encode())
        self.assertEqual(tg.find_chat_id("t", opener=op), "777")
        empty = lambda req, timeout=None: Resp(json.dumps({"ok": True, "result": []}).encode())
        self.assertIsNone(tg.find_chat_id("t", opener=empty))

    def test_load_cfg(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            self.assertIsNone(tg.load_tg_cfg(str(p)))
            with self.assertRaises(RuntimeError):
                tg.load_tg_cfg(str(p), required=True)
            p.write_text(json.dumps({"token": "t"}))
            with self.assertRaises(RuntimeError):
                tg.load_tg_cfg(str(p))
            p.write_text(json.dumps({"token": "t", "chat_id": 5}))
            self.assertEqual(tg.load_tg_cfg(str(p)), {"token": "t", "chat_id": "5"})

    def test_tls_context_verifies(self):
        import ssl
        ctx = mail_report.make_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    # ---- mail_report 통합
    def test_notify_skips_when_not_configured(self):
        with mock.patch.object(tg, "load_tg_cfg", return_value=None):
            self.assertIsNone(mail_report.notify_telegram("x"))

    def test_notify_failure_is_swallowed(self):
        def boom(cfg, text):
            raise RuntimeError("TELEGRAM_HTTP_500")
        self.assertIs(mail_report.notify_telegram("x", tg_send=boom, tg_cfg=CFG), False)

    def test_main_mail_and_telegram_independent(self):
        sent = {"mail": 0, "tg": []}
        with mock.patch("qt.report.render_all", return_value="본문 내용"), \
             mock.patch.object(mail_report, "load_mail_cfg", return_value={}), \
             mock.patch.object(mail_report, "send", side_effect=lambda *a: sent.__setitem__("mail", sent["mail"] + 1)), \
             mock.patch.object(mail_report, "notify_telegram",
                               side_effect=lambda t: sent["tg"].append(t) or True):
            with self.assertRaises(SystemExit) as cm:
                mail_report.main([])
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(sent["mail"], 1)
        self.assertIn("본문 내용", sent["tg"][0])
        self.assertIn("일일 리포트", sent["tg"][0])

    def test_main_mail_failure_still_sends_telegram(self):
        sent = []
        with mock.patch("qt.report.render_all", return_value="본문"), \
             mock.patch.object(mail_report, "load_mail_cfg", return_value={}), \
             mock.patch.object(mail_report, "send", side_effect=RuntimeError("smtp down")), \
             mock.patch.object(mail_report, "notify_telegram", side_effect=lambda t: sent.append(t) or True):
            with self.assertRaises(SystemExit) as cm:
                mail_report.main([])
        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(len(sent), 1)

    def test_main_report_error_still_alerts(self):
        sent = []
        with mock.patch("qt.report.render_all", side_effect=ValueError("x")), \
             mock.patch.object(mail_report, "load_mail_cfg", return_value={}), \
             mock.patch.object(mail_report, "send"), \
             mock.patch.object(mail_report, "notify_telegram", side_effect=lambda t: sent.append(t) or True):
            with self.assertRaises(SystemExit):
                mail_report.main([])
        self.assertIn("⚠", sent[0])


if __name__ == "__main__":
    unittest.main()
