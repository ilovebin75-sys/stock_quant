"""quant_k2 (새 키움 계좌) 분리 검증: 로더 경로, k2 전략 복사본, 설정 충돌 여부."""
import json
import unittest
from pathlib import Path

from qt.core.common import Blocked
from qt.strategies import _module_path, load_strategy
from qt.strategies.base import BaseStrategy

ROOT = Path(__file__).resolve().parents[2]
QT = ROOT / "qt"


def _sc(sym, module=None):
    sc = {"symbol": sym, "exchange": "NASDAQ", "params": {}, "initial_position": {"shares": 0, "avg_cost": 0}}
    if module:
        sc["module"] = module
    return sc


def _fixed_budget(sid, sc):
    """TSLA 정지·예산 테스트는 가격 수준(1주 $428.57 = 60만원)에 맞춰 짜여 있어, 설정값이 바뀌어도(2026-12-01 70만원) 60만원 기준으로 검사한다."""
    if sid in ("tsla_pro", "tsls_pro"):
        sc = {**sc, "params": {**sc["params"], "a_budget_krw": "600000"} if sid == "tsla_pro" else {**sc["params"], "pause_budget_krw": "600000"}}
    return sc


class LoaderTest(unittest.TestCase):
    def test_default_path_unchanged(self):
        self.assertEqual(_module_path("qld", {}), "qt.strategies.qld")
        self.assertEqual(_module_path("x", {"module": "tqqq"}), "qt.strategies.tqqq")
        self.assertEqual(type(load_strategy("qld", _sc("QLD"))).__module__, "qt.strategies.qld")

    def test_k2_path(self):
        self.assertEqual(_module_path("qld", {"module": "k2.qld"}), "qt.k2.strategies.qld")
        for sid in ("qld", "tqqq"):
            st = load_strategy(sid, _sc(sid.upper(), "k2." + sid))
            self.assertEqual(type(st).__module__, f"qt.k2.strategies.{sid}")
            self.assertIsInstance(st, BaseStrategy)

    def test_invalid_module_blocked(self):
        for bad in ("k2.", ".qld", "k2.q-ld", "../x.qld", "k2.a.b"):
            with self.assertRaises(Blocked):
                _module_path("qld", {"module": bad})

    def test_k2_strategies_are_independent_copies(self):
        """qld/tqqq 는 k2 에서 예산 기반 수량으로 원본과 의도적으로 달라졌다. 사이클 규칙은 원본과 같아야 한다."""
        for sid in ("qld", "tqqq"):
            o = load_strategy(sid, _sc(sid.upper()))
            k = load_strategy(sid, _sc(sid.upper(), "k2." + sid))
            self.assertEqual((o.cycle_len, o.tp_resets_cycle), (k.cycle_len, k.tp_resets_cycle))


class BudgetQtyTest(unittest.TestCase):
    """k2 QLD: A, B 각각 order_budget_krw 안에서 살 수 있는 최대 주수."""
    def _ctx(self, hh, mm, shares, avg, ask, cycle_day=3):
        from datetime import datetime
        from decimal import Decimal as D
        from qt.core.common import NY
        from qt.core.types import Ctx
        now = datetime(2026, 11, 23, hh, mm, tzinfo=NY)
        return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                   cycle_no=1, cycle_day=cycle_day, filled_sells_this_cycle=0, filled_slots_today=set(), ever_bought=True,
                   shares=shares, avg_cost=D(avg), ask=D(ask), bid=D(ask), last_price=D(ask), trend=None, history_rows=[])

    def _st(self, **params):
        sc = _sc("QLD", "k2.qld")
        sc["params"] = {"fx_krw_per_usd": "1400", **params}
        return load_strategy("qld", sc)

    def test_budget_qty_a_and_b(self):
        from decimal import Decimal as D
        st = self._st(order_budget_krw="250000")
        b = [p for p in st.plan_orders(self._ctx(9, 50, 10, "61.00", "60")) if p.slot == "B"][0]
        self.assertEqual(b.price, D("60.00")); self.assertEqual(b.qty, 2)          # 25만 / (60 x 1400 = 84,000) = 2.97 -> 2
        a = [p for p in st.plan_orders(self._ctx(15, 35, 10, "61.00", "40")) if p.slot == "A"][0]
        self.assertEqual(a.price, D("44.00")); self.assertEqual(a.qty, 4)          # 25만 / (44 x 1400 = 61,600) = 4.05 -> 4
        for p in (a, b):
            self.assertLessEqual(p.price * p.qty * 1400, 250000)

    def test_budget_too_small_no_order(self):
        st = self._st(order_budget_krw="50000")                                    # 5만원 < 1주(60 x 1400)
        self.assertEqual([p.slot for p in st.plan_orders(self._ctx(9, 50, 10, "61.00", "60")) if p.side == "BUY"], [])

    def test_fixed_qty_when_no_budget(self):
        st = self._st()
        self.assertEqual([p.qty for p in st.plan_orders(self._ctx(9, 50, 10, "61.00", "60")) if p.slot == "B"], [5])

    def test_budget_typo_blocked(self):
        for bad in ("250", "25000000000", "abc"):
            with self.assertRaises(Blocked):
                self._st(order_budget_krw=bad).plan_orders(self._ctx(9, 50, 10, "61.00", "60"))


class TqqqBudgetQtyTest(BudgetQtyTest):
    """k2 TQQQ: 첫 매수/A/B 각각 order_budget_krw 안 최대 주수."""
    def _st(self, **params):
        sc = _sc("TQQQ", "k2.tqqq")
        sc["params"] = {"fx_krw_per_usd": "1400", **params}
        return load_strategy("tqqq", sc)

    def test_budget_qty_a_and_b(self):
        from decimal import Decimal as D
        st = self._st(order_budget_krw="250000")
        b = [p for p in st.plan_orders(self._ctx(9, 50, 10, "41.00", "40")) if p.slot == "B"][0]
        self.assertEqual((b.price, b.qty), (D("40.00"), 4))                        # 25만 / 56,000 = 4.46 -> 4
        a = [p for p in st.plan_orders(self._ctx(15, 35, 10, "41.00", "40")) if p.slot == "A"][0]
        self.assertEqual((a.price, a.qty), (D("46.00"), 3))                        # 25만 / (46 x 1400 = 64,400) = 3.88 -> 3
        first = [p for p in st.plan_orders(self._ctx(15, 35, 10, "41.00", "40", cycle_day=1)) if p.slot == "A"][0]
        self.assertEqual(first.qty, 3)
        for p in (a, b, first):
            self.assertLessEqual(p.price * p.qty * 1400, 250000)

    def test_fixed_qty_when_no_budget(self):
        st = self._st()
        self.assertEqual([p.qty for p in st.plan_orders(self._ctx(9, 50, 10, "41.00", "40")) if p.slot == "B"], [8])


class ConfigSeparationTest(unittest.TestCase):
    def test_no_shared_account_files(self):
        base = json.loads((ROOT / "qt_config.json").read_text())["global"]
        k2 = json.loads((ROOT / "qt_config_k2.json").read_text())["global"]
        for key in ("profile", "journal_path", "arm_file", "stop_file"):
            self.assertNotEqual(base.get(key), k2.get(key), key)
        self.assertEqual(k2["profile"], "quant_k2")

    def test_k2_strategies_point_to_k2_folder(self):
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())
        self.assertEqual(sorted(k for k, v in cfg["strategies"].items() if not v.get("group")), ["amd_pro", "amdd_pro", "amzd_pro", "amzn_pro", "avgo_pro", "avs_pro", "dspc_pro", "googl_qld", "meta_pro", "metd_pro", "mu_pro", "mud_pro", "nflx_pro", "nfxs_pro", "nvda_pro", "nvdd_pro", "orcl_pro", "orcs_pro", "pltd_pro", "pltr_pro", "psq_pro", "qld", "qqqm_pro", "schd_qld_noexit", "spcx_pro", "spcx_qld", "sso_qld", "tqqq", "tqqq_qld", "tsla_pro", "tsls_pro", "upro_qld"])
        for sid, sc in cfg["strategies"].items():
            self.assertEqual(sc["module"], "k2.nq60" if sc.get("group") == "nq60" else "k2." + sid)
            load_strategy(sid, sc)
        nq = [k for k, v in cfg["strategies"].items() if v.get("group") == "nq60"]
        self.assertGreaterEqual(len(nq), 57)                                 # 매일 순위에 따라 새 종목 자동 추가
        self.assertFalse({"nq60_tsla", "nq60_pltr", "nq60_spcx"} & set(nq))
        self.assertTrue(all(cfg["strategies"][k].get("dry_run") is False for k in nq))  # 2026-12-01 실매매 전환


class SchdQldNoexitTest(unittest.TestCase):
    """[2026-12-05] k2 schd_qld_noexit (옛 schd_qld_new): k2 QLD 규칙 + MACD 골든크로스일 때만 A/B 매수, 익절 평단 x1.30, 예산 30만원, 꺼진 상태로 생성."""
    def _ctx(self, macd, sig, h=15, m=35, shares=20, day=3, slots=()):
        from datetime import datetime
        from decimal import Decimal as D
        from qt.core.common import NY
        from qt.core.types import Ctx
        now = datetime(2026, 12, 7, h, m, tzinfo=NY)
        tr = {"closes": [], "macd": None if macd is None else D(macd), "macd_signal": None if sig is None else D(sig)}
        return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                   cycle_no=1, cycle_day=day, shares=shares, avg_cost=D("28.00") if shares else D("0"), ask=D("27.50"),
                   bid=D("27.49"), last_price=D("27.50"), existing_slots_today=set(slots), trend=tr, ever_bought=bool(shares))

    def _st(self):
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]["schd_qld_noexit"]
        return cfg, load_strategy("schd_qld_noexit", cfg)

    def test_config(self):
        cfg, st = self._st()
        self.assertTrue(cfg["enabled"]) ; self.assertIsNot(cfg.get("dry_run"), True)   # 2026-12-05 실매매 켬
        self.assertEqual((st.label, st.symbol, st.cycle_len), ("SCHD_QLD_NOEXIT", "SCHD", 20))
        self.assertEqual((cfg["params"]["order_budget_krw"], cfg["params"]["macd_gate"]), ("300000", True))
        self.assertIn(cfg["params"]["tp_multiplier"], ("1.30", "1.15"))          # 2026-12-06 Kevin: 1.30 -> 1.15
        self.assertIs(cfg["params"]["exit_enabled"], False)                  # 2026-12-05 전량 청산 없음

    def test_golden_buys_a_and_b(self):
        from decimal import Decimal as D
        _, st = self._st()
        p = {x.slot: x for x in st.plan_orders(self._ctx("0.5", "0.3"))}
        self.assertEqual(sorted(p), ["A", "B", "S"])
        cfg, _ = self._st()
        self.assertEqual(p["S"].price, (D("28.00") * D(cfg["params"]["tp_multiplier"])).quantize(D("0.01")))   # 평단 x 익절배수
        self.assertEqual((p["S"].qty, p["B"].price, p["B"].qty), (4, D("27.00"), 7))   # 20% / 평단-$1 / 30만원÷(27x1400)
        self.assertEqual((p["A"].price, p["A"].qty), (D("30.25"), 7))        # 27.50 x 1.10, 30만원÷(30.25x1400)

    def test_dead_or_no_data_no_buy(self):
        _, st = self._st()
        self.assertEqual([x.slot for x in st.plan_orders(self._ctx("0.3", "0.5"))], ["S"])   # 익절은 그대로
        self.assertEqual([x.slot for x in st.plan_orders(self._ctx(None, None))], ["S"])
        self.assertEqual(st.plan_orders(self._ctx("0.3", "0.5", shares=0, day=1)), [])       # 첫 매수도 골든크로스까지 대기
        self.assertEqual([x.slot for x in st.plan_orders(self._ctx("0.5", "0.3", shares=0, day=1))], ["A"])

    def test_no_exit(self):
        from datetime import datetime, timedelta
        from decimal import Decimal as D
        _, st = self._st()
        up = [((datetime(2026, 8, 1) + timedelta(days=i)).strftime("%Y%m%d"), D(20 + i * D("0.1"))) for i in range(100)]
        c = self._ctx("0.5", "0.3", h=15, m=36); c.trend = {**c.trend, "closes": up}   # 상승추세인데 현재가<EMA20 -> qld 면 청산
        self.assertFalse(st.wants_cancel_all(c))
        self.assertNotIn("X", [x.slot for x in st.plan_orders(c)])

    def test_wants_trend_for_gate(self):
        _, st = self._st()
        self.assertTrue(st.wants_trend(self._ctx("0.5", "0.3", h=10, m=0)))   # 아침 B 판단에도 MACD 필요


class NvdaPriceFilterTest(unittest.TestCase):
    """[2026-12-06] NVDA 롱숏 price_filter: 롱은 현재가>EMA10>EMA20, 숏은 현재가<EMA10<=EMA20 일 때만 매수. 전환·익절은 그대로."""
    def _st(self, sid, on=True):
        sc = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]
        sc = {**sc, "enabled": True, "params": {**sc["params"], "price_filter": on, "tp_enabled": True, "tp_multiplier": "1.20"}}
        sc.pop("wait_for_long", None)
        return load_strategy(sid, sc)

    def _ctx(self, f, s, px, shares=0, avg="0", ask="100.00"):
        from datetime import datetime
        from decimal import Decimal as D
        from qt.core.common import NY
        from qt.core.types import Ctx
        now = datetime(2026, 12, 7, 15, 35, tzinfo=NY)
        return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                   cycle_no=1, cycle_day=1, filled_sells_this_cycle=0, filled_slots_today=set(), ever_bought=True,
                   shares=shares, avg_cost=D(avg), ask=D(ask), bid=D(ask), last_price=D(ask),
                   trend={"ema_fast": D(f), "ema_slow": D(s), "signal_price": D(px)}, history_rows=[], existing_slots_today=set())

    def slots(self, sid, *a, **k):
        return [p.slot for p in self._st(sid, k.pop("on", True)).plan_orders(self._ctx(*a, **k))]

    def test_long(self):
        self.assertEqual(self.slots("nvda_pro", "150", "145", "155", ask="155.00"), ["A"])   # 155 > 150 > 145
        self.assertEqual(self.slots("nvda_pro", "150", "145", "149", ask="149.00"), [])      # 상승이지만 현재가 < EMA10 -> 매수 없음
        self.assertEqual(self.slots("nvda_pro", "150", "145", "149", ask="149.00", on=False), ["A"])   # 필터 끄면 예전처럼 매수

    def test_short(self):
        self.assertEqual(self.slots("nvdd_pro", "145", "150", "140", ask="20.00"), ["A"])    # 140 < 145 <= 150
        self.assertEqual(self.slots("nvdd_pro", "145", "150", "146", ask="20.00"), [])       # 하락이지만 현재가 > EMA10 -> 매수 없음

    def test_flip_and_take_profit_unchanged(self):
        self.assertEqual(self.slots("nvda_pro", "145", "150", "146", shares=3, avg="150", ask="146.00"), ["X"])   # 하락 전환: 롱 전량 매도
        self.assertEqual(self.slots("nvdd_pro", "145", "150", "146", shares=10, avg="20", ask="24.00"), ["S"])    # 24 >= 20x1.20 익절 전량


if __name__ == "__main__":
    unittest.main()


class AccountMailTest(unittest.TestCase):
    """아침 리포트: 계좌별로 따로, 제목에 [bin계좌] / [k2계좌]."""
    def _run(self, cfg_path, body="본문"):
        from unittest import mock
        from qt import mail_report
        sent = {}
        with mock.patch("qt.report.render_all", return_value=body), \
             mock.patch.object(mail_report, "load_mail_cfg", return_value={}), \
             mock.patch.object(mail_report, "send", side_effect=lambda c, s, b: sent.update(subject=s, body=b)), \
             mock.patch.object(mail_report, "notify_telegram", side_effect=lambda t: sent.update(tg=t) or True):
            with self.assertRaises(SystemExit):
                mail_report.main(["--config", str(cfg_path)])
        return sent

    def test_labels_from_configs(self):
        from qt.mail_report import account_label
        self.assertEqual(account_label(ROOT / "qt_config.json"), "bin계좌")
        self.assertEqual(account_label(ROOT / "qt_config_k2.json"), "k2계좌")
        self.assertEqual(account_label("/nonexistent.json"), "QQQM")

    def test_subject_and_telegram_carry_label(self):
        k2 = self._run(ROOT / "qt_config_k2.json")
        self.assertTrue(k2["subject"].startswith("[k2계좌] 일일 리포트"))
        self.assertTrue(k2["tg"].startswith("[k2계좌] 일일 리포트"))
        self.assertTrue(k2["body"].startswith("계좌: k2계좌"))
        b = self._run(ROOT / "qt_config.json")
        self.assertTrue(b["subject"].startswith("[bin계좌] 일일 리포트"))

    def test_empty_body_explained(self):
        self.assertIn("켜진 전략이 없습니다", self._run(ROOT / "qt_config_k2.json", body="")["body"])

    def test_k2_report_reads_k2_runner_log(self):
        g = json.loads((ROOT / "qt_config_k2.json").read_text())["global"]
        self.assertEqual(g["runner_log"], "~/stock_quant/qt_runner_k2.log")


class WeeklyLabelTest(unittest.TestCase):
    """주간 매매실적: 제목에 [bin계좌] / [k2계좌]."""
    def test_subject_label(self):
        from unittest import mock
        from qt import weekly_report as w
        with mock.patch.object(w, "collect_journal", return_value=([], [])), \
             mock.patch.object(w, "collect_account", return_value=([], [])):
            for cfg, lab in (("qt_config_k2.json", "[k2계좌]"), ("qt_config.json", "[bin계좌]")):
                subject, _ = w.render(str(ROOT / cfg), use_broker=True)
                self.assertTrue(subject.startswith(lab + " 주간 매매실적"), subject)


class QqqmPsqProTest(unittest.TestCase):
    """k2 QQQM/PSQ 롱숏: 신호는 항상 QQQM EMA10/EMA20. 상승 -> QQQM 매수 + PSQ 전량 매도, 하락 -> 반대."""
    qqqm = "251.23"
    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def _ctx(self, hh, mm, shares, avg, ask, bull):
        from datetime import datetime
        from decimal import Decimal as D
        from qt.core.common import NY
        from qt.core.types import Ctx
        now = datetime(2026, 11, 23, hh, mm, tzinfo=NY)
        tr = {"ema_fast": D("2") if bull else D("1"), "ema_slow": D("1") if bull else D("2"), "signal_price": D(self.qqqm)}
        return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                   cycle_no=1, cycle_day=1, filled_sells_this_cycle=0, filled_slots_today=set(), ever_bought=True,
                   shares=shares, avg_cost=D(avg), ask=D(ask), bid=D(ask), last_price=D(ask), trend=tr, history_rows=[],
                   existing_slots_today=set())

    def plans(self, sid, *a):
        return [(p.slot, p.side, p.qty, str(p.price)) for p in self._st(sid).plan_orders(self._ctx(*a))]

    def test_signal_symbol_is_qqqm_for_both(self):
        for sid in ("qqqm_pro", "psq_pro"):
            st = self._st(sid)
            self.assertEqual((st.signal_symbol, st.ema_fast, st.ema_slow), ("QQQM", 10, 20))
        self.assertEqual(self._st("psq_pro").symbol, "PSQ")

    def test_bull_buys_qqqm_and_sells_all_psq(self):
        q = self.plans("qqqm_pro", 15, 35, 0, "0", "100.00", True)
        self.assertEqual(q, [("A", "BUY", 3, "110.00")])                       # 50만 / (100 x 1400) = 3.57 -> 3주
        p = self.plans("psq_pro", 15, 35, 5, "30.00", "30.00", True)
        self.assertEqual(p, [("X", "SELL", 5, "29.10")])                       # 전량, bid x 0.97

    def test_bear_buys_psq_and_sells_all_qqqm(self):
        self.assertEqual(self.plans("psq_pro", 15, 35, 0, "0", "30.00", False), [("A", "BUY", 8, "33.00")])   # QQQM 1주 $251.23 / $30 = 8.37 -> 8
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 3, "250.00", "240.00", False), [("X", "SELL", 3, "232.80")])

    def test_qqqm_at_251_buys_one_share_with_400k(self):
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "251.23", True), [("A", "BUY", 1, "276.35")])   # 1주 351,722원

    def test_psq_budget_follows_qqqm_price(self):
        self.qqqm = "300.00"
        self.assertEqual(self.plans("psq_pro", 15, 35, 0, "0", "30.00", False)[0][2], 10)             # $300 / $30 = 10
        self.qqqm = "25.00"
        self.assertEqual(self.plans("psq_pro", 15, 35, 0, "0", "30.00", False)[0][2], 0)              # 1주도 못 삼 -> 엔진이 건너뜀
        self.qqqm = "251.23"
        for p in self.plans("psq_pro", 15, 35, 0, "0", "30.00", False):
            self.assertLessEqual(8 * 30, 251.23)

    def test_take_profit_at_107pct_intraday(self):
        for sid in ("qqqm_pro", "psq_pro"):
            self.assertEqual(self.plans(sid, 11, 0, 3, "100.00", "107.00", True), [("S", "SELL", 3, "107.00")])
            self.assertEqual(self.plans(sid, 11, 0, 3, "100.00", "106.99", True), [])

    def test_qqqm_budget_450k(self):
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "300.00", True), [("A", "BUY", 1, "330.00")])   # 42만원 <= 45만원 -> 1주
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "160.00", True), [("A", "BUY", 2, "176.00")])   # 45만/224,000 = 2.01 -> 2주
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "330.00", True), [])                           # 46.2만원 > 45만원 -> 정지(주문 없음)


class QqqmPauseTest(unittest.TestCase):
    """QQQM 1주 > 45만원(=$321.43 @1400): qqqm_pro/psq_pro 매수·매도 정지, QQQM 홀딩.
    홀딩 중 15:30 현재가 < 일목 전환선 또는 < 구름 하단 -> QQQM 전량 매도. 다시 1주 이상 살 수 있으면 기본 방식."""
    def _hlc(self, start=250.0, step=1.0, n=90):
        from decimal import Decimal as D
        out = []
        for i in range(n):
            c = start + step * i
            out.append((f"2026{(i // 28) + 7:02d}{(i % 28) + 1:02d}", D(str(c + 1)), D(str(c - 1)), D(str(c))))
        return out                                                         # 250 -> 339 꾸준한 상승

    def _ctx(self, hh, mm, shares, avg, price, bull=True, hlc=True):
        from datetime import datetime
        from decimal import Decimal as D
        from qt.core.common import NY
        from qt.core.types import Ctx
        now = datetime(2026, 11, 23, hh, mm, tzinfo=NY)
        tr = {"ema_fast": D("2") if bull else D("1"), "ema_slow": D("1") if bull else D("2"), "signal_price": D(price),
              "hlc": self._hlc() if hlc else None}
        return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                   cycle_no=1, cycle_day=1, filled_sells_this_cycle=0, filled_slots_today=set(), ever_bought=True,
                   shares=shares, avg_cost=D(avg), ask=D(price), bid=D(price), last_price=D(price), trend=tr, history_rows=[],
                   existing_slots_today=set())

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_pause_threshold_follows_450k_budget(self):
        st = self._st("qqqm_pro")
        self.assertFalse(st.paused(self._ctx(15, 35, 0, "0", "321.42")))     # 449,988원 -> 1주
        self.assertTrue(st.paused(self._ctx(15, 35, 0, "0", "321.43")))      # 450,002원 -> 0주 -> 정지
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]
        self.assertEqual(cfg["psq_pro"]["params"]["pause_budget_krw"], cfg["qqqm_pro"]["params"]["a_budget_krw"])

    def test_paused_no_buy_no_take_profit_no_flip(self):
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "345.00"), [])                 # 매수 없음
        self.assertEqual(self.plans("qqqm_pro", 11, 0, 3, "300.00", "345.00"), [])             # 평단x1.07 넘어도 익절 없음
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 3, "300.00", "345.00", bull=False), [])  # 하락 신호여도 전환 매도 없음
        self.assertEqual(self.plans("psq_pro", 15, 35, 0, "0", "345.00", bull=False), [])        # PSQ 매수 없음
        self.assertEqual(self.plans("psq_pro", 11, 0, 5, "30.00", "345.00"), [])                 # PSQ 도 매도 없음

    def test_paused_ichimoku_exit_sells_all_qqqm(self):
        st = self._st("qqqm_pro")
        hold = self._ctx(15, 35, 3, "300.00", "345.00")
        self.assertEqual(st._ichi_exit(hold)[0], [])                                          # 전환선·구름 위: 홀딩
        drop = self._ctx(15, 35, 3, "300.00", "330.00")                                       # 전환선(최근 9봉 중간 ~$336) 아래
        why, x = st._ichi_exit(drop)
        self.assertIn("below_tenkan", why)
        self.assertEqual([(p.slot, p.side, p.qty) for p in st.plan_orders(drop)], [("X", "SELL", 3)])
        self.assertEqual(self.plans("qqqm_pro", 11, 0, 3, "300.00", "330.00"), [])              # 15:30 전에는 판단 안 함
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 3, "300.00", "330.00", hlc=False), [])  # 일목 데이터 없으면 홀딩

    def test_resume_normal_when_affordable_again(self):
        self.assertEqual(self.plans("qqqm_pro", 15, 35, 0, "0", "300.00"), [("A", "BUY", 1)])
        self.assertEqual(self.plans("psq_pro", 15, 35, 0, "0", "300.00", bull=False)[0][:2], ("A", "BUY"))


class TslaTslsProTest(unittest.TestCase):
    """k2 TSLA/TSLS 롱숏: qqqm_pro/psq_pro 와 같은 로직. TSLA 60만원 안 최대 주수, TSLS 는 TSLA 1주 금액, 익절 x1.15,
    TSLA 1주 > 60만원(=$428.57 @1400) 이면 정지·홀딩."""
    _ctx = QqqmPauseTest._ctx
    _hlc = QqqmPauseTest._hlc

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty, str(p.price)) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_config_and_signal(self):
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]
        self.assertEqual(cfg["tsls_pro"]["params"]["pause_budget_krw"], cfg["tsla_pro"]["params"]["a_budget_krw"])
        for sid, sym in (("tsla_pro", "TSLA"), ("tsls_pro", "TSLS")):
            st = self._st(sid)
            self.assertEqual((st.symbol, st.signal_symbol, st.label), (sym, "TSLA", sid.upper()))

    def test_buy_qty_and_pause_threshold(self):
        self.assertEqual(self.plans("tsla_pro", 15, 35, 0, "0", "400.00"), [("A", "BUY", 1, "440.00")])    # 56만원 -> 1주
        self.assertEqual(self.plans("tsla_pro", 15, 35, 0, "0", "210.00"), [("A", "BUY", 2, "231.00")])    # 60만/294,000 = 2.04 -> 2주
        self.assertFalse(self._st("tsla_pro").paused(self._ctx(15, 35, 0, "0", "428.57")))
        self.assertTrue(self._st("tsla_pro").paused(self._ctx(15, 35, 0, "0", "428.58")))
        self.assertEqual(self.plans("tsla_pro", 15, 35, 0, "0", "450.00"), [])                              # 정지
        self.assertEqual(self.plans("tsls_pro", 15, 35, 0, "0", "450.00", bull=False), [])                  # TSLS 도 정지

    def test_tsls_buys_one_tsla_worth(self):
        self.assertEqual(self.plans("tsls_pro", 15, 35, 0, "0", "400.00", bull=False)[0][:3], ("A", "BUY", 1))   # $400 / 매도호가 $400
        st = self._st("tsls_pro")
        c = self._ctx(15, 35, 0, "0", "400.00", bull=False)
        from dataclasses import replace
        from decimal import Decimal as D
        c = replace(c, ask=D("25.00"), bid=D("25.00"))                                                     # TSLS $25 -> 400/25 = 16주
        self.assertEqual([(p.slot, p.qty) for p in st.plan_orders(c)], [("A", 16)])

    def test_take_profit_follows_config(self):
        """익절 = 평단 x 설정 tp_multiplier (2026-12-07 1.15 -> 1.08) 에 닿으면 보유 전량."""
        from decimal import Decimal as D
        for sid in ("tsla_pro", "tsls_pro"):
            m = D(json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]["params"]["tp_multiplier"])
            tgt = (D("300.00") * m).quantize(D("0.01"))
            self.assertEqual(self.plans(sid, 11, 0, 2, "300.00", str(tgt)), [("S", "SELL", 2, str(tgt))])
            self.assertEqual(self.plans(sid, 11, 0, 2, "300.00", str(tgt - D("0.01"))), [])


class TslaPauseSameAsQqqmTest(unittest.TestCase):
    """TSLA 1주 > 60만원: QQQM 과 같은 정지·홀딩 — 매수/익절/전환 없음, TSLS 도 정지, 일목 이탈 시 TSLA 전량 매도, 내려오면 복귀."""
    _ctx = QqqmPauseTest._ctx

    def _hlc(self, start=360.0, step=1.0, n=90):
        from decimal import Decimal as D
        return [(f"2026{(i // 28) + 7:02d}{(i % 28) + 1:02d}", D(str(start + step * i + 1)), D(str(start + step * i - 1)),
                 D(str(start + step * i))) for i in range(n)]                     # 360 -> 449 상승

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_paused_no_buy_tp_flip_for_both(self):
        self.assertEqual(self.plans("tsla_pro", 15, 35, 0, "0", "455.00"), [])                    # 매수 없음
        self.assertEqual(self.plans("tsla_pro", 11, 0, 2, "380.00", "455.00"), [])                # 평단x1.15 넘어도 익절 없음
        self.assertEqual(self.plans("tsla_pro", 15, 35, 2, "380.00", "455.00", bull=False), [])   # 하락 신호여도 전환 매도 없음
        self.assertEqual(self.plans("tsls_pro", 15, 35, 0, "0", "455.00", bull=False), [])        # TSLS 매수 없음
        self.assertEqual(self.plans("tsls_pro", 11, 0, 5, "10.00", "455.00"), [])                 # TSLS 매도 없음

    def test_paused_ichimoku_exit(self):
        st = self._st("tsla_pro")
        hold = self._ctx(15, 35, 2, "380.00", "455.00")
        self.assertEqual(st._ichi_exit(hold)[0], [])                                            # 전환선·구름 위: 홀딩
        drop = self._ctx(15, 35, 2, "380.00", "440.00")                                         # 전환선(~$446) 아래, 여전히 정지 구간
        self.assertTrue(st.paused(drop))
        self.assertIn("below_tenkan", st._ichi_exit(drop)[0])
        self.assertEqual([(p.slot, p.side, p.qty) for p in st.plan_orders(drop)], [("X", "SELL", 2)])

    def test_resume_when_affordable(self):
        self.assertEqual(self.plans("tsla_pro", 15, 35, 0, "0", "420.00"), [("A", "BUY", 1)])


class NvdaProTest(unittest.TestCase):
    """k2 NVDA/NVDD 롱숏: 35만원 안 최대 주수(NVDA 1주 > 35만원 = $250 초과 시 정지), 익절 없음(tp_enabled=false)."""
    _ctx = QqqmPauseTest._ctx
    _hlc = QqqmPauseTest._hlc

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_take_profit_follows_config(self):
        """[2026-12-06] 익절 켬(평단 x1.20 전량). 설정에서 tp_enabled=false 면 예전처럼 익절 없음."""
        for sid in ("nvda_pro", "nvdd_pro"):
            on = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]["params"].get("tp_enabled") is not False
            self.assertEqual(self.plans(sid, 11, 0, 2, "100.00", "200.00"), [("S", "SELL", 2)] if on else [])   # 평단 2배

    def test_budget_350k_and_pause(self):
        self.assertEqual(self.plans("nvda_pro", 15, 35, 0, "0", "200.00"), [("A", "BUY", 1)])   # 28만원 -> 1주
        self.assertEqual(self.plans("nvda_pro", 15, 35, 0, "0", "120.00"), [("A", "BUY", 2)])   # 35만/168,000 = 2.08 -> 2주
        self.assertTrue(self._st("nvda_pro").paused(self._ctx(15, 35, 0, "0", "250.01")))
        self.assertEqual(self.plans("nvdd_pro", 15, 35, 0, "0", "260.00", bull=False), [])
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]
        self.assertEqual(cfg["nvdd_pro"]["params"]["pause_budget_krw"], cfg["nvda_pro"]["params"]["a_budget_krw"])

    def test_flip_still_sells_all(self):
        self.assertEqual(self.plans("nvda_pro", 15, 35, 2, "180.00", "190.00", bull=False), [("X", "SELL", 2)])


class BudgetReportLineTest(unittest.TestCase):
    """아침 리포트: 1주도 못 사면 [예산 부족] 줄 + 메일 제목에 '예산부족'."""
    def _snap(self, ask):
        from decimal import Decimal as D
        from qt.core.types import Snapshot
        return Snapshot(broker_qty=0, broker_poss_qty=0, broker_avg_cost=None, open_orders=0, cash_orderable=D("1000"),
                        ask=D(ask), bid=D(ask), quote_date="20261123", cash_date="20261123", last_price=D(ask))

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def test_long_side_lines(self):
        ok = self._st("tsla_pro").budget_status(self._snap("400.00"))
        self.assertTrue(ok.startswith("[예산] TSLA") and "1주 매수 가능" in ok)
        bad = self._st("tsla_pro").budget_status(self._snap("450.00"))
        self.assertTrue(bad.startswith("[예산 부족] TSLA") and "정지" in bad and "428.57" in bad)
        self.assertTrue(self._st("qqqm_pro").budget_status(self._snap("330.00")).startswith("[예산 부족] QQQM"))
        self.assertTrue(self._st("nvda_pro").budget_status(self._snap("260.00")).startswith("[예산 부족] NVDA"))

    def test_short_side_and_qld_tqqq_lines(self):
        self.assertIn("함께 정지", self._st("tsls_pro").budget_status(self._snap("20.00")))
        self.assertTrue(self._st("qld").budget_status(self._snap("69.00")).startswith("[예산] QLD"))
        self.assertTrue(self._st("tqqq").budget_status(self._snap("200.00")).startswith("[예산 부족] TQQQ"))   # 230 x 1400 > 25만

    def test_line_in_report_and_subject_tag(self):
        from datetime import datetime
        from qt.core.common import NY
        from qt.report import build_report
        st = self._st("tsla_pro")
        txt = build_report(st, [], [], self._snap("450.00"), datetime(2026, 11, 23, 8, 0, tzinfo=NY),
                           budget_status=st.budget_status(self._snap("450.00")))
        self.assertIn("[예산 부족] TSLA", txt)
        sent = AccountMailTest()._run(ROOT / "qt_config_k2.json", body="[예산 부족] TSLA 1주 ...")
        self.assertIn("예산부족", sent["subject"])
        self.assertNotIn("예산부족", AccountMailTest()._run(ROOT / "qt_config_k2.json", body="정상")["subject"])


class MetaProTest(unittest.TestCase):
    """k2 META/METD 롱숏: META 100만원 안 최대 주수(1주 > $714.29 정지), METD 는 META 1주 금액, 익절 x1.07."""
    _ctx = QqqmPauseTest._ctx
    _hlc = QqqmPauseTest._hlc

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty, str(p.price)) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_config_signal_and_sync(self):
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]
        self.assertEqual(cfg["metd_pro"]["params"]["pause_budget_krw"], cfg["meta_pro"]["params"]["a_budget_krw"])
        for sid, sym in (("meta_pro", "META"), ("metd_pro", "METD")):
            st = self._st(sid)
            self.assertEqual((st.symbol, st.signal_symbol, st.label), (sym, "META", sid.upper()))

    def test_buy_qty_pause_and_tp(self):
        self.assertEqual(self.plans("meta_pro", 15, 35, 0, "0", "560.00"), [("A", "BUY", 1, "616.00")])   # 78.4만원 -> 1주
        self.assertEqual(self.plans("meta_pro", 15, 35, 0, "0", "350.00"), [("A", "BUY", 2, "385.00")])   # 100만/49만 = 2.04 -> 2주
        self.assertFalse(self._st("meta_pro").paused(self._ctx(15, 35, 0, "0", "714.28")))
        self.assertTrue(self._st("meta_pro").paused(self._ctx(15, 35, 0, "0", "714.29")))
        self.assertEqual(self.plans("metd_pro", 15, 35, 0, "0", "750.00", bull=False), [])
        for sid in ("meta_pro", "metd_pro"):
            self.assertEqual(self.plans(sid, 11, 0, 1, "500.00", "535.00"), [("S", "SELL", 1, "535.00")])
            self.assertEqual(self.plans(sid, 11, 0, 1, "500.00", "534.99"), [])


class NflxAmdProTest(unittest.TestCase):
    """k2 NFLX/NFXS (20만원, 익절 1.10), AMD/AMDD (100만원, 익절 1.05). 로직은 tsla_pro 와 동일."""
    _ctx = QqqmPauseTest._ctx
    _hlc = QqqmPauseTest._hlc

    def _st(self, sid):
        return load_strategy(sid, _fixed_budget(sid, json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"][sid]))

    def plans(self, sid, *a, **k):
        return [(p.slot, p.side, p.qty, str(p.price)) for p in self._st(sid).plan_orders(self._ctx(*a, **k))]

    def test_config(self):
        cfg = json.loads((ROOT / "qt_config_k2.json").read_text())["strategies"]
        for lid, sid, lsym, ssym in (("nflx_pro", "nfxs_pro", "NFLX", "NFXS"), ("amd_pro", "amdd_pro", "AMD", "AMDD")):
            self.assertEqual(cfg[sid]["params"]["pause_budget_krw"], cfg[lid]["params"]["a_budget_krw"])
            for k, sym in ((lid, lsym), (sid, ssym)):
                st = self._st(k)
                self.assertEqual((st.symbol, st.signal_symbol, st.label), (sym, lsym, k.upper()))
                self.assertEqual(cfg[k]["enabled"], cfg[lid]["enabled"])             # 한 쌍은 같이 켜고 끈다

    def test_nflx_budget_pause_tp(self):
        self.assertEqual(self.plans("nflx_pro", 15, 35, 0, "0", "56.73"), [("A", "BUY", 2, "62.40")])   # 20만/79,422 = 2.5 -> 2주
        self.assertTrue(self._st("nflx_pro").paused(self._ctx(15, 35, 0, "0", "142.86")))              # 200,004원 > 20만
        self.assertFalse(self._st("nflx_pro").paused(self._ctx(15, 35, 0, "0", "142.85")))
        for sid in ("nflx_pro", "nfxs_pro"):
            self.assertEqual(self.plans(sid, 11, 0, 3, "50.00", "55.00"), [("S", "SELL", 3, "55.00")])
            self.assertEqual(self.plans(sid, 11, 0, 3, "50.00", "54.99"), [])

    def test_amd_budget_pause_tp(self):
        self.assertEqual(self.plans("amd_pro", 15, 35, 0, "0", "424.39"), [("A", "BUY", 1, "466.83")])  # 59.4만원 -> 1주
        self.assertTrue(self._st("amd_pro").paused(self._ctx(15, 35, 0, "0", "714.29")))
        self.assertEqual(self.plans("amdd_pro", 15, 35, 0, "0", "750.00", bull=False), [])
        for sid in ("amd_pro", "amdd_pro"):
            self.assertEqual(self.plans(sid, 11, 0, 1, "400.00", "420.00"), [("S", "SELL", 1, "420.00")])
            self.assertEqual(self.plans(sid, 11, 0, 1, "400.00", "419.99"), [])


class K2ManualSellTest(unittest.TestCase):
    """[k2] 롱숏전략 전부: 증권앱에서 직접 판 수량을 장부에 자동 반영 (auto_rebase_manual_sell=true)."""

    def test_all_k2_pro_have_auto_rebase(self):
        import json
        from pathlib import Path
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        pro = [k for k in cfg if k.endswith("_pro")]
        self.assertGreaterEqual(len(pro), 24)
        for k in pro:
            self.assertIs(cfg[k].get("auto_rebase_manual_sell"), True, k)

    def test_k2_pro_manual_sell_rebased(self):
        """앱에서 전부 판 경우(0주)와 일부 판 경우(1주) 모두 장부가 키움 수량으로 맞춰지고 차단되지 않는다."""
        import json, tempfile
        from pathlib import Path
        from qt.core import journal
        from qt.core.engine import run_strategy
        from qt.strategies import load_strategy
        from qt.tests.test_core import G, FakeSession, at
        from qt.tests.test_tqqq_pro import PIO
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        for sid in [k for k in cfg if k.endswith("_pro")]:
            for broker_qty in (0, 1):
                s = {**cfg[sid], "initial_position": {"shares": 3, "avg_cost": "50"}}
                db = Path(tempfile.mkdtemp()) / "j.sqlite3"
                journal.initialize(db)
                row = {"ord_dt": "20261130", "ord_no": "000077777", "stk_cd": s["symbol"], "slby_tp_nm": "매도",
                       "ord_qty": str(3 - broker_qty), "cntr_qty": str(3 - broker_qty), "ord_remnq": "0", "cntr_uv": "55.00"}
                rep = run_strategy(load_strategy(sid, s), s, G, db, FakeSession(2),
                                   PIO(bull=True, qty=broker_qty, avg="50", rows=[row]), at(11, 0))
                self.assertEqual(rep["status"], "OK", (sid, broker_qty, rep.get("reason")))
                self.assertEqual(rep["preflight"]["shares"], broker_qty, sid)
                self.assertIn("수동 매도 감지", rep["notes"][0], sid)

    def test_k2_pro_manual_buy_rebased(self):
        """앱에서 직접 산 경우: 주문내역에 프로그램 밖 매수 체결이 있으면 장부를 키움 수량/평단으로 맞추고 계속,
        근거가 없으면 차단. 플래그가 없는 전략(bin계좌)은 예전처럼 차단."""
        import json, tempfile
        from pathlib import Path
        from qt.core import journal
        from qt.core.engine import run_strategy
        from qt.strategies import load_strategy
        from qt.tests.test_core import G, FakeSession, at
        from qt.tests.test_tqqq_pro import PIO
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]

        def go(s, rows, qty=5):
            db = Path(tempfile.mkdtemp()) / "j.sqlite3"
            journal.initialize(db)
            return run_strategy(load_strategy(s["_sid"], s), s, G, db, FakeSession(2),
                                PIO(bull=True, qty=qty, avg="52", rows=rows), at(11, 0))

        for sid in [k for k in cfg if k.endswith("_pro")]:
            s = {**cfg[sid], "_sid": sid, "initial_position": {"shares": 3, "avg_cost": "50"}}
            self.assertIs(s.get("auto_rebase_manual_buy"), True, sid)
            row = {"ord_dt": "20261130", "ord_no": "000088888", "stk_cd": s["symbol"], "slby_tp_nm": "매수",
                   "ord_qty": "2", "cntr_qty": "2", "ord_remnq": "0", "cntr_uv": "55.00"}
            rep = go(s, [row])
            self.assertEqual(rep["status"], "OK", (sid, rep.get("reason")))
            self.assertEqual(rep["preflight"]["shares"], 5, sid)
            self.assertIn("수동 매수 감지", rep["notes"][0], sid)
            self.assertEqual(go(s, [])["status"], "BLOCKED", sid)                       # 근거 없음
        s = {**cfg["tsla_pro"], "_sid": "tsla_pro", "initial_position": {"shares": 3, "avg_cost": "50"},
             "auto_rebase_manual_buy": False}
        row = {"ord_dt": "20261130", "ord_no": "000088888", "stk_cd": "TSLA", "slby_tp_nm": "매수",
               "ord_qty": "2", "cntr_qty": "2", "ord_remnq": "0", "cntr_uv": "55.00"}
        self.assertEqual(go(s, [row])["status"], "BLOCKED")

    def test_k2_pair_ema_same(self):
        """롱숏전략은 롱·숏 두 전략이 같은 EMA 로 신호를 봐야 한다 (TSLA·AVGO·PLTR·MU = 12/30, 나머지 10/20)."""
        import json
        from pathlib import Path
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        pairs = {"tsla_pro": "tsls_pro", "avgo_pro": "avs_pro", "pltr_pro": "pltd_pro", "mu_pro": "mud_pro",
                 "nflx_pro": "nfxs_pro", "orcl_pro": "orcs_pro", "spcx_pro": "dspc_pro"}
        ema = lambda k: (cfg[k]["params"].get("ema_fast", 10), cfg[k]["params"].get("ema_slow", 20))
        for a, b in pairs.items():
            self.assertEqual(ema(a), ema(b), a)
        for k in ("tsla_pro", "avgo_pro", "pltr_pro", "mu_pro"):
            self.assertEqual(ema(k), (12, 30), k)
        for k in ("nflx_pro", "orcl_pro", "spcx_pro"):
            self.assertEqual(ema(k), (10, 20), k)

    def test_k2_qld_tqqq_no_first_entry_gate(self):
        """[2026-11-23] QLD·TQQQ 맨 처음 시작 조건(MACD/RSI) 없음: 처음 날에도 15:30 에 A 를 낸다. 같은 종목은 한 전략만 켠다."""
        import json
        from datetime import datetime
        from decimal import Decimal
        from pathlib import Path
        from types import SimpleNamespace
        from qt.core.common import NY
        from qt.strategies import load_strategy
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        self.assertNotEqual(cfg["tqqq"]["enabled"], cfg["tqqq_qld"]["enabled"])   # 같은 종목은 한 전략만 켠다
        for sid, px in (("qld", "80.00"), ("tqqq", "60.00")):
            self.assertIs(cfg[sid]["params"]["first_entry_gate"], False, sid)   # [2026-11-29] tqqq 는 끄고 tqqq_qld 로 전환
            st = load_strategy(sid, cfg[sid])
            ctx = SimpleNamespace(now_ny=datetime(2026, 11, 23, 15, 35, tzinfo=NY), ever_bought=False, shares=0,
                                  avg_cost=Decimal("0"), ask=Decimal(px), bid=Decimal(px), cycle_day=1,
                                  filled_slots_today=set(), existing_slots_today=set(), filled_sells_this_cycle=0,
                                  trend={"rsi14": Decimal("80"), "macd": Decimal("-1"), "macd_signal": Decimal("1")})
            self.assertFalse(st.wants_trend(ctx), sid)                     # 조건을 보지 않으므로 추세 조회도 불필요
            slots = [p.slot for p in st.plan_orders(ctx)]
            self.assertEqual(slots, ["A"], sid)                            # RSI 80, MACD<시그널 이어도 A 를 낸다

    def test_k2_all_manual_flags(self):
        """k2계좌 모든 전략(QLD·TQQQ 포함): 앱 직접 매수·매도 자동 반영, 열린 주문이 있어도 반영."""
        import json
        from pathlib import Path
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        for k, v in cfg.items():
            for f in ("auto_rebase_manual_sell", "auto_rebase_manual_buy", "auto_rebase_allow_open_orders"):
                self.assertIs(v.get(f), True, (k, f))

    def test_rebase_with_open_order_counts_later_fills(self):
        """열린 주문(부분체결 2주)이 있는 채로 장부를 재설정한 뒤 그 주문이 더 체결되면(+3주) 그만큼만 장부에 더한다."""
        import tempfile
        from decimal import Decimal
        from pathlib import Path
        from types import SimpleNamespace
        from qt.core import journal
        from qt.core.engine import ledger_position, buy_rebase
        from qt.core.types import OrderPlan
        db = Path(tempfile.mkdtemp()) / "j.sqlite3"
        journal.initialize(db)
        st = SimpleNamespace(strategy_id="qld", symbol="QLD", history_start="20261120", initial_shares=10,
                             initial_cost=Decimal("50"))
        key = journal.reserve(db, strategy_id="qld", symbol="QLD", trading_day="20261123",
                              plan=OrderPlan("B", "BUY", 5, "LIMIT", Decimal("49"), "avg-1"))
        journal.claim_send(db, key)
        journal.set_state(db, key, "PARTIAL", broker_order_no="000011111", filled_qty=2)
        journal.set_meta(db, key, fill_price="49")
        rows = journal.intents(db, "qld")
        led = ledger_position(st, rows)
        self.assertEqual(led["shares"], 12)
        hist = [{"ord_dt": "20261123", "ord_no": "000099999", "stk_cd": "QLD", "slby_tp_nm": "매수",
                 "ord_qty": "4", "cntr_qty": "4", "ord_remnq": "0", "cntr_uv": "52"},
                {"ord_dt": "20261123", "ord_no": "000011111", "stk_cd": "QLD", "slby_tp_nm": "매수",
                 "ord_qty": "5", "cntr_qty": "2", "ord_remnq": "3", "cntr_uv": "49"}]
        snap = SimpleNamespace(broker_qty=16, broker_avg_cost=Decimal("50.25"))
        led2, note = buy_rebase(db, st, rows, hist, led, None, "20261123", snap, allow_open=True)
        self.assertEqual(led2["shares"], 16)
        self.assertIn("수동 매수 감지", note)
        journal.set_state(db, key, "FILLED", filled_qty=5)                     # 열린 주문이 3주 더 체결
        led3 = ledger_position(st, journal.intents(db, "qld"), journal.last_rebase(db, "qld"))
        self.assertEqual(led3["shares"], 19)
        # 같은 날 같은 수동 매수(4주)를 다시 근거로 쓰지 않는다: 근거 없이 1주 더 많으면 차단
        from qt.core.common import Blocked
        with self.assertRaises(Blocked):
            buy_rebase(db, st, journal.intents(db, "qld"), hist, led3, journal.last_rebase(db, "qld"), "20261123",
                       SimpleNamespace(broker_qty=20, broker_avg_cost=Decimal("50")), allow_open=True)

    def test_k2_short_waits_for_long_first(self):
        """[2026-11-23] 롱으로 시작: 인버스는 짝 롱 전략이 처음 매수하기 전까지 하락 신호여도 사지 않는다."""
        import json, tempfile
        from pathlib import Path
        from qt.core import journal
        from qt.core.engine import run_strategy
        from qt.core.types import OrderPlan
        from qt.strategies import load_strategy
        from qt.tests.test_core import ARM, G, FakeSession, FakeTransport, at
        from qt.tests.test_tqqq_pro import PIO
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        shorts = [k for k in cfg if k.endswith("_pro") and cfg[k].get("wait_for_long")]
        self.assertGreaterEqual(len(shorts), 10)       # [2026-12-06] nvdd_pro·orcs_pro 는 기다림 없이 바로 시작(wait_for_long 제거)
        for sid in shorts:
            s = {**cfg[sid], "enabled": True, "params": {**cfg[sid]["params"], "price_filter": False}}   # 이 테스트는 '롱 먼저' 규칙만 본다
            db = Path(tempfile.mkdtemp()) / "j.sqlite3"
            journal.initialize(db)
            tr = FakeTransport()
            rep = run_strategy(load_strategy(sid, s), s, G, db, FakeSession(2), PIO(bull=False, qty=0), at(15, 35),
                               live=True, transport=tr, arm_token=ARM)
            self.assertEqual([c["slot"] for c in tr.calls], [], (sid, rep.get("reason")))   # 롱 시작 전: 인버스 매수 없음
            lid = s["wait_for_long"]                                                       # 롱이 한 번 매수한 뒤
            k = journal.reserve(db, strategy_id=lid, symbol=cfg[lid]["symbol"], trading_day="20261120",
                                plan=OrderPlan("A", "BUY", 1, "LOC", 1, "x"))
            journal.claim_send(db, k); journal.set_state(db, k, "ACKED", broker_order_no="1")
            tr2 = FakeTransport()
            run_strategy(load_strategy(sid, s), s, G, db, FakeSession(2), PIO(bull=False, qty=0), at(15, 36),
                         live=True, transport=tr2, arm_token=ARM)
            self.assertEqual([c["slot"] for c in tr2.calls], ["A"], sid)

    def test_k2_qld_exit_25min_before_close(self):
        """[2026-11-28] qld/spcx_qld 청산: 폐장 25분 전~10분 전, EMA20>EMA60 이고 현재가<EMA20 -> 미체결 취소 + 보유 50% 매도(X) [2026-12-09]."""
        import json
        from datetime import datetime, timedelta
        from decimal import Decimal
        from pathlib import Path
        from qt.core.common import NY
        from qt.core.types import Ctx
        from qt.strategies import load_strategy
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        day0 = datetime(2026, 8, 1)
        up = [(str((day0 + timedelta(days=i)).strftime("%Y%m%d")), Decimal(100 + i)) for i in range(100)]   # 상승추세: EMA20>EMA60
        for sid in ("qld", "spcx_qld", "tqqq_qld", "upro_qld", "sso_qld"):
            st = load_strategy(sid, cfg[sid])
            close = datetime(2026, 11, 30, 16, 0, tzinfo=NY)
            def mk(h, m, px, slots=()):
                return Ctx(now_ny=datetime(2026, 11, 30, h, m, tzinfo=NY), session_open=close.replace(hour=9, minute=30),
                           session_close=close, cycle_no=1, cycle_day=3, shares=40, avg_cost=Decimal("150"),
                           ask=Decimal(px), bid=Decimal(px), last_price=Decimal(px), existing_slots_today=set(slots),
                           trend={"closes": up}, ever_bought=True)
            low = "150"                                                     # 현재가 < EMA20(약 190) -> 청산
            c = mk(15, 36, low)
            self.assertTrue(st.wants_trend(c), sid)
            self.assertTrue(st.wants_cancel_all(c), sid)
            plans = st.plan_orders(c)
            self.assertEqual([(p.slot, p.side, p.qty) for p in plans], [("X", "SELL", 20)], sid)      # [2026-12-09] 보유 40주의 50%
            self.assertEqual(plans[0].price, Decimal("145.50"))             # bid x 0.97
            c = mk(15, 32, low)                                             # 폐장 28분 전: 청산 시간 전 -> A 매수(청산 없음)
            self.assertFalse(st.wants_cancel_all(c), sid)
            self.assertIn("A", [p.slot for p in st.plan_orders(c)], sid)
            c = mk(15, 36, "195")                                           # 현재가 > EMA20 -> 청산 없음
            self.assertFalse(st.wants_cancel_all(c), sid)
            self.assertNotIn("X", [p.slot for p in st.plan_orders(c)], sid)
            self.assertEqual(st.plan_orders(mk(15, 55, low, slots={"X"})), [], sid)   # 청산한 날은 이후 주문 없음
            early = datetime(2026, 11, 27, 13, 0, tzinfo=NY)                 # 조기폐장: 12:35~12:50
            c = mk(12, 36, low); c.session_close = early; c.now_ny = datetime(2026, 11, 27, 12, 36, tzinfo=NY)
            self.assertTrue(st.wants_cancel_all(c), sid)

    def test_k2_qld_a_below_own_take_profit(self):
        """[2026-12-01] 자전거래 방지: A(LOC) 한도가 같은 전략의 익절 매도가 이상이면 익절가 - 1센트로 낮춘다 (TQQQ 11/30 거절 사례)."""
        import json
        from datetime import datetime
        from decimal import Decimal
        from pathlib import Path
        from qt.core.common import NY
        from qt.core.types import Ctx
        from qt.strategies import load_strategy
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        st = load_strategy("tqqq_qld", {**cfg["tqqq_qld"], "params": {**cfg["tqqq_qld"]["params"], "exit_enabled": False}})
        now = datetime(2026, 11, 30, 15, 31, tzinfo=NY)
        ctx = Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
                  cycle_no=1, cycle_day=2, shares=77, avg_cost=Decimal("47.37"), ask=Decimal("50.65"), bid=Decimal("50.64"),
                  last_price=Decimal("50.65"), ever_bought=True)
        p = {x.slot: x for x in st.plan_orders(ctx)}
        self.assertEqual(p["S"].price, Decimal("54.48"))                 # 47.37 x 1.15
        self.assertEqual(p["A"].price, Decimal("54.47"))                 # 50.65 x 1.10 = 55.72 -> 54.47
        ctx.ask = Decimal("45.00"); p = {x.slot: x for x in st.plan_orders(ctx)}
        self.assertEqual(p["A"].price, Decimal("49.50"))                 # 익절가보다 낮으면 그대로

    def test_k2_a_window_relative_to_close(self):
        """[2026-11-26] A 매수·전환 시간창 = 마감 30분 전 ~ 10분 전. 조기폐장(13:00)이면 12:30~12:50."""
        import json
        from datetime import datetime
        from decimal import Decimal
        from pathlib import Path
        from types import SimpleNamespace
        from qt.core.common import NY
        from qt.strategies import load_strategy
        cfg = json.load(open(Path(__file__).resolve().parents[2] / "qt_config_k2.json"))["strategies"]
        for sid in ("qld", "tqqq", "tsla_pro", "tsls_pro", "mu_pro"):
            st = load_strategy(sid, cfg[sid])
            win = st._window if hasattr(st, "_window") else st._a_window
            for close_h, inside, outside in ((16, (15, 35), (12, 35)), (13, (12, 35), (15, 35))):
                close = datetime(2026, 11, 27, close_h, 0, tzinfo=NY)
                mk = lambda hm: SimpleNamespace(now_ny=datetime(2026, 11, 27, hm[0], hm[1], tzinfo=NY), session_close=close)
                self.assertTrue(win(mk(inside)), (sid, close_h, inside))
                self.assertFalse(win(mk(outside)), (sid, close_h, outside))
            close = datetime(2026, 11, 27, 13, 0, tzinfo=NY)
            self.assertFalse(win(SimpleNamespace(now_ny=datetime(2026, 11, 27, 12, 50, tzinfo=NY), session_close=close)), sid)


class ManualCancelTest(unittest.TestCase):
    """[2026-12-02] 앱에서 직접 취소한 주문: 키움 미체결 목록에 없고 낸 지 3분이 지났으면 장부도 취소로 정리 (멈추지 않음)."""
    def test_cancelled_in_app(self):
        import tempfile
        from datetime import datetime, timedelta, timezone
        from decimal import Decimal
        from types import SimpleNamespace
        from qt.core import journal
        from qt.core.engine import manual_cancel_reconcile
        from qt.core.types import OrderPlan
        with tempfile.TemporaryDirectory() as tmp:
            db = tmp + "/j.sqlite3"
            journal.initialize(db)
            keys = {}
            for slot, side, no in (("S", "SELL", "000030812"), ("B", "BUY", "000035089"), ("A", "BUY", "000063551")):
                k = journal.reserve(db, strategy_id="qld", symbol="QLD", trading_day="20261201",
                                    plan=OrderPlan(slot, side, 5, "LIMIT", Decimal("70"), ""))
                journal.claim_send(db, k)
                sent = (datetime.now(timezone.utc) - timedelta(minutes=1 if slot == "A" else 30)).isoformat()
                journal.set_meta(db, k, sent_utc=sent)
                journal.set_state(db, k, "ACKED", broker_order_no=no, expect=("UNKNOWN",))
                keys[slot] = k
            rows = journal.intents(db, "qld")
            snap = SimpleNamespace(open_order_nos=("000030812",), open_orders=1)       # 키움에는 S 만 남음 (B 는 앱에서 취소)
            n = manual_cancel_reconcile(db, rows, [], snap, datetime.now(timezone.utc))
            st = {it["slot"]: it["state"] for it in journal.intents(db, "qld")}
            self.assertEqual(n, 1)
            self.assertEqual(st, {"S": "ACKED", "B": "CANCELLED", "A": "ACKED"})        # A 는 방금 낸 주문이라 그대로
            self.assertEqual(manual_cancel_reconcile(db, journal.intents(db, "qld"), [], SimpleNamespace(open_order_nos=None, open_orders=0),
                                                     datetime.now(timezone.utc)), 0)    # 주문번호를 못 읽으면 아무것도 안 함


class ReconcileCancelQtyTest(unittest.TestCase):
    """[2026-12-02] 키움 주문내역의 cncl_qty(취소수량)로 앱 취소를 바로 반영 (실제 12/1 QLD B 주문내역 형식)."""
    def test_cncl_qty_marks_cancelled(self):
        import tempfile
        from datetime import datetime, timezone
        from decimal import Decimal
        from types import SimpleNamespace
        from qt.core import journal
        from qt.core.common import NY
        from qt.core.engine import reconcile
        from qt.core.types import OrderPlan
        with tempfile.TemporaryDirectory() as tmp:
            db = tmp + "/j.sqlite3"; journal.initialize(db)
            k = journal.reserve(db, strategy_id="qld", symbol="QLD", trading_day="20261201", plan=OrderPlan("B", "BUY", 5, "LIMIT", Decimal("70.38"), ""))
            journal.claim_send(db, k); journal.set_state(db, k, "ACKED", broker_order_no="000039105", expect=("UNKNOWN",))
            rows = [{"ord_dt": "20261201", "ord_no": "000039105", "stk_cd": "QLD", "slby_tp_nm": "매수", "ord_qty": "000000000005",
                     "cntr_qty": "000000000000", "ord_remnq": "000000000000", "ord_uv": "70.3800", "cntr_uv": "0.0000", "cncl_qty": "000000000005"}]
            io = SimpleNamespace(orders=lambda st: rows, snapshot=lambda st, sc: SimpleNamespace(open_orders=1))
            st = SimpleNamespace(strategy_id="qld", symbol="QLD")
            reconcile(db, io, st, {}, datetime(2026, 12, 1, 15, 0, tzinfo=NY))
            self.assertEqual(journal.intents(db, "qld")[0]["state"], "CANCELLED")


class OrderSummaryTest(unittest.TestCase):
    """[2026-12-02] 아침 리포트 맨 앞 주문 점검표: 전략별 매수·매도 체결/미체결 건수 + 미체결 사유 + 멈춤 기록."""
    def test_table(self):
        import json
        from qt.order_summary import build, classify
        cfg = json.load(open(ROOT / "qt_config_k2.json"))
        def it(sid, sym, slot, side, qty, no, state="ACKED"):
            return {"strategy_id": sid, "symbol": sym, "trading_day": "20261201", "slot": slot, "side": side, "qty": qty,
                    "limit_price": "1", "broker_order_no": no, "state": state, "filled_qty": 0}
        intents = [it("qld", "QLD", "B", "BUY", 5, "000039105"), it("qld", "QLD", "S", "SELL", 12, "000031267"),
                   it("tsla_pro", "TSLA", "A", "BUY", 1, "000063563"), it("nq60_amzn", "AMZN", "E", "BUY", 1, "000064001"),
                   it("tqqq_qld", "TQQQ", "A", "BUY", 8, None, "REJECTED")]
        hist = [{"ord_dt": "20261201", "ord_no": "000039105", "stk_cd": "QLD", "ord_qty": "5", "cntr_qty": "0", "cncl_qty": "5"},
                {"ord_dt": "20261201", "ord_no": "000031267", "stk_cd": "QLD", "ord_qty": "12", "cntr_qty": "0", "cncl_qty": "0"},
                {"ord_dt": "20261201", "ord_no": "000063563", "stk_cd": "TSLA", "ord_qty": "1", "cntr_qty": "1"},
                {"ord_dt": "20261201", "ord_no": "000064001", "stk_cd": "AMZN", "ord_qty": "1", "cntr_qty": "1"},
                {"ord_dt": "20261201", "ord_no": "000067824", "stk_cd": "QLD", "ord_qty": "5", "cntr_qty": "0"}]
        txt = build(cfg, intents, hist, "20261201", {"qld": {"OPEN_ORDER_COUNT_MISMATCH": 3}})
        self.assertIn("| qld | QLD | B,S | 0 | 0 | 1 | 1 | 1 | ⚠", txt)               # B 취소·익절 소멸, 앱 주문 1건, 멈춤 기록 -> ⚠
        self.assertIn("| tqqq_qld | TQQQ | A | 0 | 0 | 1 | 0 |  | ⚠", txt)          # 키움 거절 -> ⚠
        self.assertIn("| tsla_pro | TSLA | A | 1 | 0 | 0 | 0 |  |\n", txt)        # 정상 -> 표시 없음
        idle = next(k for k, v in cfg["strategies"].items() if v.get("enabled") and v.get("group") != "nq60"
                    and k not in {i["strategy_id"] for i in intents})                    # 켜져 있지만 그날 주문이 없는 전략
        self.assertIn(f"| {idle} | {cfg['strategies'][idle]['symbol']} | 없음 | 0 | 0 | 0 | 0 |", txt)
        self.assertIn("| nq60_amzn | AMZN | E | 1 | 0 | 0 | 0 |", txt)
        self.assertIn("| NQ60 소계 | - | 1건 | 1 | 0 | 0 | 0 |", txt); self.assertIn("| 합계 | | 5건 | 2 | 0 | 2 | 1 | 1 |", txt)
        self.assertIn("키움 거절", txt); self.assertIn("취소됨", txt); self.assertIn("가격 미도달", txt)
        self.assertIn("qld: OPEN_ORDER_COUNT_MISMATCH (3회)", txt)
        self.assertEqual(classify(intents[2], hist[2])[0], "체결")
        # [2026-12-05] 시간 초과 1회성: ⚠ 없음 + 안내 문구, 지금도 멈춘 전략만 ⚠
        t2 = build(cfg, intents, hist, "20261201", {"tsla_pro": {"키움 응답 시간 초과": 1}}, set())
        self.assertIn("| tsla_pro | TSLA | A | 1 | 0 | 0 | 0 |  |\n", t2)
        self.assertIn("tsla_pro: 키움 응답 시간 초과 (1회) · 지금은 풀림", t2); self.assertIn("1회성", t2)
        t3 = build(cfg, intents, hist, "20261201", {"tsla_pro": {"키움 응답 시간 초과": 1}}, {"tsla_pro"})
        self.assertIn("| tsla_pro | TSLA | A | 1 | 0 | 0 | 0 |  | ⚠", t3); self.assertIn("지금도 멈춤 ⚠", t3)

    def test_blocked_window(self):
        import tempfile
        from qt.order_summary import blocked_info, RUNS_WINDOW
        old = '[\n  {\n    "strategy": "qld",\n    "status": "BLOCKED",\n    "reason": "OPEN_ORDER_COUNT_MISMATCH"\n  }\n]\n'
        ok = '[\n  {\n    "strategy": "qld",\n    "status": "OK"\n  }\n]\n'
        to = '[\n  {\n    "strategy": "tsla_pro",\n    "status": "BLOCKED",\n    "reason": "UNEXPECTED_TimeoutExpired: Command x timed out"\n  }\n]\n'
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
            f.write(old + ok * (RUNS_WINDOW + 5) + to + ok)
        b, still = blocked_info(f.name)
        self.assertEqual(b, {"tsla_pro": {"키움 응답 시간 초과": 1}})        # 100회보다 오래된 멈춤은 빠짐
        self.assertEqual(still, set())
