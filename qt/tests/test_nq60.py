"""[k2 2026-11-29] NQ60 전략 규칙 검사 (순수 함수, 브로커 없음)."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

from qt.core.common import NY, Blocked
from qt.core.types import Ctx
from qt.strategies import load_strategy

ROOT = Path(__file__).resolve().parents[2]


def closes_series(n=100, start=100.0, step=0.0, last=None):
    d0 = datetime(2026, 7, 1)
    out = [((d0 + timedelta(days=i)).strftime("%Y%m%d"), D(str(round(start + step * i + (1 if i % 2 else -1), 4)))) for i in range(n)]
    if last is not None:
        out[-1] = (out[-1][0], D(str(last)))
    return out


def sc_for(sym="AAPL", tmp=None):
    cfg = json.load(open(ROOT / "qt_config_k2.json"))["strategies"]
    sc = json.loads(json.dumps(cfg["nq60_" + sym.lower()]))
    if tmp:
        sc["params"]["scan_dir"] = tmp
    return sc


def row(slot, side, qty, px, day, state="FILLED", t="2026-11-30T15:00:00"):
    return {"intent_key": f"x:{day}:{slot}", "slot": slot, "side": side, "qty": qty, "filled_qty": qty if state in ("FILLED", "PARTIAL") else 0,
            "fill_price": str(px) if state in ("FILLED", "PARTIAL") else None, "trading_day": day, "state": state, "created_utc": f"{day}{t}"}


def mk(st, closes, h=15, m=35, ask="100", bid=None, shares=0, rows=(), slots=(), group=0, day=(2026, 12, 1)):
    now = datetime(*day, h, m, tzinfo=NY)
    return Ctx(now_ny=now, session_open=now.replace(hour=9, minute=30), session_close=now.replace(hour=16, minute=0),
               cycle_no=1, cycle_day=1, shares=shares, avg_cost=D("0"), ask=D(ask), bid=D(bid or ask), last_price=D(ask),
               existing_slots_today=set(slots), trend={"closes": closes}, history_rows=list(rows), group_entries_today=group)


class NQ60Test(unittest.TestCase):
    def setUp(self):
        self.st = load_strategy("nq60_aapl", sc_for())

    def test_config_57_dry_run(self):
        cfg = json.load(open(ROOT / "qt_config_k2.json"))["strategies"]
        nq = {k: v for k, v in cfg.items() if v.get("group") == "nq60"}
        self.assertGreaterEqual(len(nq), 57)                 # 새 종목은 후보 찾기가 자동 추가
        used = {str(v.get("symbol", "")).upper() for v in cfg.values() if v.get("enabled") and v.get("group") != "nq60"}
        for k, v in nq.items():
            on = str(v["symbol"]).upper() not in used                 # [2026-12-06] 다른 k2 전략이 쓰는 종목(예: NVDA 롱숏)은 nq60 쪽을 끔
            self.assertTrue(v["dry_run"] is False and v["enabled"] is on and v["module"] == "k2.nq60", k)   # 2026-12-01 실매매
            self.assertTrue(v["auto_rebase_manual_sell"] and v["auto_rebase_manual_buy"] and v["auto_rebase_allow_open_orders"], k)
            self.assertEqual(v["params"]["stop_k"], "3"); self.assertEqual(v["params"]["add_k"], "0.5")
            self.assertEqual(v["params"]["unit_krw"], "500000")

    def _cross(self):
        c = closes_series(100, 100, 0.0)                 # 횡보 (EMA20 ~100)
        c[-2] = (c[-2][0], D("99"))                     # 전전날 EMA20 아래
        c[-1] = (c[-1][0], D("103"))                    # 전날 EMA20 위로 돌파 마감
        return c

    def test_entry_when_above_ema20_ema55(self):
        p = self.st.plan_orders(mk(self.st, self._cross(), ask="104"))
        self.assertEqual([(x.slot, x.side, x.order_type) for x in p], [("E", "BUY", "LOC")])
        self.assertEqual(p[0].qty, int(500000 // (104 * 1400)))           # 50만원 안 최대 주수 = 3
        self.assertEqual(p[0].price, D("114.40"))                          # 매도호가 x 1.10

    def test_no_entry_cases(self):
        c = self._cross()
        self.assertEqual(self.st.plan_orders(mk(self.st, c, ask="95")), [])          # 현재가 EMA20 아래
        self.assertEqual(self.st.plan_orders(mk(self.st, c, ask="104", h=15, m=20)), [])   # 마감 30분 전 이전
        self.assertEqual(self.st.plan_orders(mk(self.st, c, ask="104", group=2)), [])      # 오늘 이미 2종목 진입
        nc = closes_series(100, 100, 0.0); nc[-2] = (nc[-2][0], D("103")); nc[-1] = (nc[-1][0], D("103.5"))
        self.assertEqual(self.st.plan_orders(mk(self.st, nc, ask="104")), [])        # 전날 이미 위 (돌파 아님)
        self.assertEqual(self.st.plan_orders(mk(self.st, [(d, v * 5) for d, v in c], ask="520")), [])    # 1주 > 50만원

    def test_add_stop_exit(self):
        c = closes_series(100, 100, 0.0)               # 하루 변화 절대값 = 2 -> N = 2
        e = row("E", "BUY", 3, "100", "20261130")
        # 2차: 100 + 0.5 x 2 = 101 이상
        p = self.st.plan_orders(mk(self.st, c, h=11, m=0, ask="101.2", shares=3, rows=[e]))
        self.assertEqual([(x.slot, x.side, x.order_type) for x in p], [("U2", "BUY", "LIMIT")])
        self.assertEqual(self.st.plan_orders(mk(self.st, c, h=11, m=0, ask="100.8", shares=3, rows=[e])), [])
        # 손절: 100 - 3 x 2 = 94 이하
        p = self.st.plan_orders(mk(self.st, c, h=11, m=0, ask="94", bid="94", shares=3, rows=[e]))
        self.assertEqual([(x.slot, x.side, x.qty) for x in p], [("L1", "SELL", 3)])
        # 차수별 손절: 2차(102)만 102 - 6 = 96 이하
        u2 = row("U2", "BUY", 2, "102", "20261201", t="2026-12-01T16:00:00")
        p = self.st.plan_orders(mk(self.st, c, h=11, m=0, day=(2026, 12, 2), ask="95.5", bid="95.5", shares=5, rows=[e, u2]))
        self.assertEqual([(x.slot, x.qty) for x in p], [("L2", 2)])
        # 손절 나온 포지션은 추가 매수 없음
        l2 = row("L2", "SELL", 2, "95.5", "20261202", t="2026-12-02T16:00:00")
        self.assertEqual(self.st.plan_orders(mk(self.st, c, h=11, m=0, day=(2026, 12, 3), ask="110", shares=3, rows=[e, u2, l2])), [])
        # 청산: 다음 거래일부터 마감 30분 전 현재가 < EMA10
        p = self.st.plan_orders(mk(self.st, c, day=(2026, 12, 1), ask="97", bid="97", shares=3, rows=[e]))
        self.assertEqual([(x.slot, x.qty) for x in p], [("X", 3)])
        self.assertEqual(self.st.plan_orders(mk(self.st, c, day=(2026, 11, 30), ask="99.5", bid="99.5", shares=3,
                                                rows=[row("E", "BUY", 3, "100", "20261130")])), [])   # 매수 당일은 청산 없음

    def test_max_4_units(self):
        c = closes_series(100, 100, 0.0)
        rs = [row("E", "BUY", 3, "100", "20261130"), row("U2", "BUY", 3, "101", "20261201", t="2026-12-01T15:00:00"),
              row("U3", "BUY", 3, "102", "20261201", t="2026-12-01T15:10:00"), row("U4", "BUY", 3, "103", "20261201", t="2026-12-01T15:20:00")]
        self.assertEqual(self.st.plan_orders(mk(self.st, c, h=11, m=0, day=(2026, 12, 2), ask="110", shares=12, rows=rs)), [])

    def test_manual_trades_follow_broker(self):
        """[2026-12-01] 앱 직접 매매: 멈추지 않고 차수 장부를 키움 수량에 맞춘다."""
        c = closes_series(100, 100, 0.0)               # N = 2
        rs = [row("E", "BUY", 3, "100", "20261130"), row("U2", "BUY", 3, "101", "20261201", t="2026-12-01T15:00:00")]
        st = self.st.units(mk(self.st, c, h=11, m=0, day=(2026, 12, 2), ask="101", shares=4, rows=rs), c)   # 앱에서 2주 매도
        self.assertEqual({k: u["qty"] for k, u in st["units"].items()}, {1: 3, 2: 1})                  # 높은 차수(2차)부터 뺌
        st = self.st.units(mk(self.st, c, h=11, m=0, day=(2026, 12, 2), ask="101", shares=8, rows=rs), c)   # 앱에서 2주 매수
        self.assertEqual({k: u["qty"] for k, u in st["units"].items()}, {1: 3, 2: 5})                  # 마지막 차수에 더함
        # 장부 재설정(rebase) 뒤: 보유 전체를 한 차수(키움 평단)로 합치고, 그 뒤 체결은 이어서 반영
        ctx = mk(self.st, c, h=11, m=0, day=(2026, 12, 3), ask="101", shares=10, rows=rs + [row("U3", "BUY", 2, "103", "20261203", t="2026-12-03T15:00:00")])
        ctx.last_rebase = {"created_utc": "20261202T10:00:00", "trading_day": "20261202", "shares": 8, "avg_cost": "100.75"}
        st = self.st.units(ctx, c)
        self.assertEqual({k: (u["qty"], str(u["px"])) for k, u in st["units"].items()}, {2: (8, "100.75"), 3: (2, "103")})
        self.assertEqual(st["top"], 3)
        p = self.st.plan_orders(mk(self.st, c, h=11, m=0, day=(2026, 12, 2), ask="102.1", shares=4, rows=rs))   # 2차 101 + 0.5x2 = 102 이상
        self.assertEqual([x.slot for x in p], ["U3"])                                                  # 멈추지 않고 다음 차수 진행

    def test_stop_file(self):
        """[2026-12-01] ~/stock_quant/STOP_nq60 이 있으면 NQ60 만 멈춘다 (보유 중이어도 주문 없음)."""
        with tempfile.TemporaryDirectory() as tmp:
            sc = sc_for(); sc["params"]["stop_file"] = str(Path(tmp, "STOP_nq60"))
            st = load_strategy("nq60_aapl", sc)
            now = datetime(2026, 12, 1, 11, 0, tzinfo=NY); s = {"close": now.replace(hour=16, minute=0)}
            c = closes_series(100, 100, 0.0); e = row("E", "BUY", 3, "100", "20261130")
            self.assertEqual([x.slot for x in st.plan_orders(mk(st, c, h=11, m=0, ask="94", bid="94", shares=3, rows=[e]))], ["L1"])
            Path(tmp, "STOP_nq60").write_text("")
            self.assertEqual(st.idle_reason(now, s, 3, [e]), "NQ60_STOP_FILE")
            self.assertEqual(st.plan_orders(mk(st, c, h=11, m=0, ask="94", bid="94", shares=3, rows=[e])), [])

    def test_idle_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = load_strategy("nq60_aapl", sc_for(tmp=tmp))
            now = datetime(2026, 12, 1, 15, 35, tzinfo=NY); s = {"close": now.replace(hour=16, minute=0)}
            self.assertEqual(st.idle_reason(now, s, 0, []), "NQ60_NO_SCAN_FILE")
            Path(tmp, "scan_20261201.json").write_text(json.dumps({"setups": ["MSFT"]}))
            self.assertEqual(st.idle_reason(now, s, 0, []), "NQ60_NOT_CANDIDATE")
            Path(tmp, "scan_20261201.json").write_text(json.dumps({"setups": ["AAPL"]}))
            self.assertIsNone(st.idle_reason(now, s, 0, []))
            self.assertEqual(st.idle_reason(now.replace(hour=11), s, 0, []), "NQ60_CANDIDATE_WAIT_WINDOW")
            self.assertIsNone(st.idle_reason(now.replace(hour=11), s, 3, []))          # 보유 중이면 항상 실행


class NQ60UniverseTest(unittest.TestCase):
    """[2026-11-29] 상위 60 매일 갱신 + 다른 k2 전략 종목 제외 + 새 종목 설정 자동 추가 + 시가총액 순 실행."""
    def test_parse_and_rank(self):
        from qt.k2.nq60_scan import parse_nasdaq, ranked
        body = {"data": {"data": {"rows": [{"symbol": "MSFT", "marketCap": "3,890,000,000,000"},
                                           {"symbol": "GOOG", "marketCap": "3,620,000,000,000"},
                                           {"symbol": "NVDA", "marketCap": "5,330,000,000,000"},
                                           {"symbol": "bad sym", "marketCap": "1"}]}}}
        self.assertEqual(ranked(parse_nasdaq(json.dumps(body))), ["NVDA", "MSFT"])      # 큰 순서, GOOG 제외

    def test_universe_excludes_other_k2_strategies(self):
        from qt.k2.nq60_scan import universe_of
        cfg = json.load(open(ROOT / "qt_config_k2.json"))
        top = ["AAPL", "TSLA", "NVDA", "PLTR", "SPCX", "MSFT"]
        used = {str(v.get("symbol", "")).upper() for v in cfg["strategies"].values() if v.get("enabled") and v.get("group") != "nq60"}
        uni, excl = universe_of(top, cfg, top_n=6)                                       # 켜진 k2 전략 종목은 제외 (설정 상태를 그대로 따름)
        self.assertEqual(uni, [s for s in top if s not in used])
        self.assertEqual(excl, sorted(s for s in top if s in used))
        self.assertIn("SPCX", excl)                                                        # spcx_qld 는 켜져 있음
        cfg["strategies"]["spcx_qld"]["enabled"] = False                                 # 끄면 NQ60 대상
        self.assertIn("SPCX", universe_of(["AAPL", "SPCX"], cfg, top_n=2)[0])

    def test_ensure_config_adds_new_symbol(self):
        from qt.k2.nq60_scan import ensure_config
        cfg = json.load(open(ROOT / "qt_config_k2.json"))
        added = ensure_config(cfg, ["AAPL", "NEWX"], "20261201")
        self.assertEqual(added, ["NEWX"])
        n = cfg["strategies"]["nq60_newx"]
        self.assertEqual((n["symbol"], n["module"], n["group"], n["dry_run"], n["history_start"]), ("NEWX", "k2.nq60", "nq60", False, "20261201"))
        self.assertEqual(ensure_config(cfg, ["NEWX"], "20261202"), [])


    def test_exclude_held_not_bought_by_nq60(self):
        from qt.k2.nq60_scan import exclude_held
        uni, ex = exclude_held(["AAPL", "TSLA", "NVDA", "MSFT"], {"TSLA": 2, "NVDA": 3}, {"NVDA": 3, "TSLA": 0})
        self.assertEqual(uni, ["AAPL", "NVDA", "MSFT"])          # NVDA 는 NQ60 이 산 것이라 계속 관리
        self.assertEqual(ex, ["TSLA"])                            # 끈 전략이 남긴 TSLA 2주 -> 정리될 때까지 제외

    def test_order_and_idle_by_universe(self):
        from qt.k2.strategies.nq60 import order_ids
        with tempfile.TemporaryDirectory() as tmp:
            cfg = json.load(open(ROOT / "qt_config_k2.json"))
            for v in cfg["strategies"].values():
                if v.get("group") == "nq60":
                    v["params"]["scan_dir"] = tmp
            Path(tmp, "scan_20261201.json").write_text(json.dumps({"universe": ["MSFT", "AAPL"], "setups": ["AAPL"]}))
            now = datetime(2026, 12, 1, 15, 35, tzinfo=NY)
            ids = order_ids(["nq60_aapl", "qld", "nq60_msft", "nq60_nvda"], cfg, now)
            self.assertEqual(ids, ["qld", "nq60_msft", "nq60_aapl", "nq60_nvda"])
            st = load_strategy("nq60_nvda", cfg["strategies"]["nq60_nvda"]); s = {"close": now.replace(hour=16, minute=0)}
            self.assertEqual(st.idle_reason(now, s, 0, []), "NQ60_NOT_IN_UNIVERSE")
            self.assertIsNone(st.idle_reason(now, s, 4, []))                                   # 보유 중이면 계속 관리


if __name__ == "__main__":
    unittest.main()
