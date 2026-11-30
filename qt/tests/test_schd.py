"""SCHD 전략 테스트 (공통 엔진/안전검사는 test_core 에서 검증, 여기선 SCHD 회차 규칙만).
골든크로스 = MACD > 시그널 (flag True), 데드크로스 = MACD <= 시그널 (flag False)."""
import json
import math
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from qt.core import journal
from qt.core.common import Blocked
from qt.core.engine import run_strategy
from qt.core.indicators import compute_trend
from qt.core.types import OrderPlan
from qt.strategies import load_strategy
from qt.strategies.schd import macd_flags, qty_for, replay, weekly_macd_by_day, zero_flags
from qt.tests.test_core import ARM, G, Base, FakeIO, FakeTransport, at
from qt.tests.test_qld import QSession

CFG = json.loads((Path(__file__).resolve().parent / "template_config.json").read_text())["strategies"]["schd"]
D = [f"2026{m:02d}{d:02d}" for m in (10, 11) for d in range(1, 32) if not (m == 11 and d == 31)]


def F(*golden):
    return [(Decimal(0), Decimal(0), g) for g in golden]


def run_rp(golden, filled_days=(), start=None, start_on="golden_cross"):
    days = D[:len(golden)]
    return replay(days, F(*golden), start or D[0], lambda d: d in set(filled_days), start_on=start_on)


def closes_(st, kind="CLOSE"):
    return [x[3] for x in st["log"] if x[1].startswith(kind)]


# ---------------------------------------------------------------------------------------------
class ReplayRules(unittest.TestCase):
    def test_qty_tables(self):
        self.assertEqual([qty_for(True, n) for n in range(0, 11)], [0, 8, 4, 2, 1, 1, 1, 1, 1, 0, 0])  # 골든: 5~8회차 1주, 9회차~ 금지
        self.assertEqual([qty_for(False, n) for n in range(0, 8)], [0, 1, 2, 4, 8, 0, 0, 0])     # 데드: 5회차~ 매수 금지

    def test_start_only_on_first_golden_cross(self):
        st = run_rp([True, True, False])                       # 골든 상태로 출발 -> 데드크로스만 발생: 시작 안 함(회차 0)
        self.assertFalse(st["started"]); self.assertEqual((st["n"], st["next_qty"]), (0, 0))
        st = run_rp([False, False, True])                      # 데드 -> 골든 첫 크로스: 1회차, 다음날 8주
        self.assertTrue(st["started"]); self.assertEqual((st["golden"], st["n"], st["next_qty"]), (True, 1, 8))

    def test_dead_cross_start_option(self):
        st = run_rp([True, False], start_on="dead_cross")
        self.assertEqual((st["golden"], st["n"], st["next_qty"]), (False, 1, 1))

    def test_user_example_fill_miss_and_cross_switch(self):
        # D2 골든크로스(1회차 8) D3 체결 -> 종가 2회차(4) D4 미체결 -> 1, 종가 +1 = 2(4)
        # D5 체결, 데드크로스 -> 1회차(1주)  D6 미체결 -> 0, 종가 +1 = 1(1주)  D7 체결, 골든크로스 -> 1회차(8)
        g = [False, False, True, True, True, False, False, True]
        st = run_rp(g, filled_days=[D[3], D[5], D[7]])
        self.assertEqual((st["golden"], st["n"], st["next_qty"]), (True, 1, 8))
        ev = st["log"]
        self.assertIn((D[2], "CLOSE_GOLDEN", 1, 8), ev)
        self.assertIn((D[3], "FILL", 1, 8), ev)               # 1회차 확정
        self.assertIn((D[3], "CLOSE_GOLDEN", 2, 4), ev)
        self.assertIn((D[4], "MISS", 1, 4), ev)               # 2회차 미체결 -> 1회차로 확정
        self.assertIn((D[4], "CLOSE_GOLDEN", 2, 4), ev)       # 다음날 다시 2회차(4주)
        self.assertIn((D[5], "CLOSE_DEAD", 1, 1), ev)         # 데드크로스 -> 1회차 1주
        self.assertIn((D[6], "MISS", 0, 1), ev)               # 1회차 미체결 -> 0
        self.assertIn((D[6], "CLOSE_DEAD", 1, 1), ev)

    def test_first_buy_miss_goes_back_to_zero_then_retries_8(self):
        st = run_rp([False, True, True])                       # D1 1회차, D2 미체결 -> 0, D2 종가 골든 유지 -> 1회차 8주 재시도
        self.assertEqual((st["n"], st["next_qty"]), (1, 8))

    def test_golden_all_filled_then_stops_from_round_9(self):
        st = run_rp([False] + [True] * 10, filled_days=D)
        self.assertEqual(closes_(st), [8, 4, 2, 1, 1, 1, 1, 1, 0, 0])
        self.assertEqual((st["n"], st["next_qty"]), (10, 0))    # 0주 회차는 주문이 없어 차감 없음

    def test_golden_tail_miss_decrements_like_other_rounds(self):
        days = D[:9]
        miss = days[7]                                          # 6회차(1주) 미체결 -> 5회차 확정 -> 종가 +1 = 6회차 (5회차~ 1주)
        st = run_rp([False] + [True] * 8, filled_days=[d for d in days if d != miss])
        self.assertIn((miss, "MISS", 5, 1), st["log"])
        self.assertEqual((st["n"], st["next_qty"]), (7, 1))

    def test_dead_sequence_then_stops_buying_without_decrement(self):
        st = run_rp([False, True] + [False] * 8, filled_days=D)
        self.assertEqual(closes_(st, "CLOSE_DEAD"), [1, 2, 4, 8, 0, 0, 0, 0])
        self.assertEqual((st["n"], st["next_qty"]), (8, 0))     # 0주 회차는 주문이 없어 차감 없음

    def test_round_10_then_cross_resets_to_1(self):
        st = run_rp([False] + [True] * 10 + [False], filled_days=D)
        self.assertIn((D[10], "CLOSE_GOLDEN", 10, 0), st["log"])     # 골든 10회차는 매수 금지
        self.assertEqual((st["golden"], st["n"], st["next_qty"]), (False, 1, 1))   # 11회차가 아니라 데드 1회차

    def test_zero_filter_add_mode_adds_1_share(self):
        g = [False, True] + [False] * 7                         # D2~D8 데드 1~7회차
        bz = [False] * 4 + [True] * 5                           # D4~ 0선 아래
        st = replay(D[:9], F(*g), D[0], lambda d: True, start_on="golden_cross", below_zero=bz, zero_mode="add")
        self.assertEqual([(x[1], x[3]) for x in st["log"] if x[1].startswith("CLOSE_DEAD")],
                         [("CLOSE_DEAD", 1), ("CLOSE_DEAD", 2), ("CLOSE_DEAD_ZERO", 5), ("CLOSE_DEAD_ZERO", 9),
                          ("CLOSE_DEAD_ZERO", 1), ("CLOSE_DEAD_ZERO", 1), ("CLOSE_DEAD_ZERO", 1)])
        st2 = replay(D[:3], F(False, True, True), D[0], lambda d: True, below_zero=[True] * 3, zero_mode="add")
        self.assertEqual(st2["next_qty"], 4)                   # 골든 2회차 4주: 0선 무관 (+1 없음)

    def test_zero_filter_floor_mode_buys_1_where_table_is_0(self):
        g = [False, True] + [False] * 7                         # D2~D8 데드 1~7회차
        bz = [False] * 4 + [True] * 5                           # D4~ 0선 아래
        st = replay(D[:9], F(*g), D[0], lambda d: True, start_on="golden_cross", below_zero=bz, zero_mode="floor")
        self.assertEqual([(x[1], x[3]) for x in st["log"] if x[1].startswith("CLOSE_DEAD")],
                         [("CLOSE_DEAD", 1), ("CLOSE_DEAD", 2), ("CLOSE_DEAD_ZERO", 4), ("CLOSE_DEAD_ZERO", 8),
                          ("CLOSE_DEAD_ZERO", 1), ("CLOSE_DEAD_ZERO", 1), ("CLOSE_DEAD_ZERO", 1)])

    def test_zero_filter_replace_mode_always_1_and_golden_untouched(self):
        g = [False, True, False, False, False]
        bz = [True] * 5
        st = replay(D[:5], F(*g), D[0], lambda d: True, start_on="golden_cross", below_zero=bz, zero_mode="replace")
        self.assertEqual([x[3] for x in st["log"] if x[1].startswith("CLOSE")], [8, 1, 1, 1])   # 골든 8주는 필터 무관

    def test_zero_filter_miss_decrements(self):
        g = [False, True] + [False] * 7
        bz = [True] * 9
        days = D[:9]
        st = replay(days, F(*g), D[0], lambda d: d != days[7], start_on="golden_cross", below_zero=bz, zero_mode="floor")
        self.assertIn((days[7], "MISS", 4, 1), st["log"])     # 데드 5회차(필터 1주) 미체결 -> 4회차

    def test_weekly_macd_matches_pandas_weekly_resample(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas 없음")
        cl = wave(400)
        days, closes = [d for d, _ in cl], [c for _, c in cl]
        w = weekly_macd_by_day(days, closes)
        s = pd.Series([float(c) for c in closes], index=pd.to_datetime(days))
        wk = s.resample("W-FRI").last()
        m = wk.ewm(span=12, adjust=False).mean() - wk.ewm(span=26, adjust=False).mean()
        last_of_week = {}
        for i, d in enumerate(days):
            last_of_week[pd.Timestamp(d).to_period("W-FRI")] = i
        for per, i in list(last_of_week.items())[-30:]:
            self.assertAlmostEqual(float(w[i]), m[per.end_time.normalize()], places=8)
        flags = macd_flags(closes)
        self.assertEqual(zero_flags(days, closes, flags, "off"), [False] * len(days))
        both = zero_flags(days, closes, flags, "daily_or_weekly")
        self.assertEqual(both, [a or b for a, b in zip(zero_flags(days, closes, flags, "daily"),
                                                         zero_flags(days, closes, flags, "weekly"))])

    def test_cross_before_history_start_is_ignored(self):
        st = run_rp([False, True, True, True], start=D[2])      # 골든크로스(D1)가 시작일 이전
        self.assertFalse(st["started"])

    def test_macd_flags_match_pandas_definition(self):
        closes = [Decimal(str(30 + 2 * math.sin(i / 7))) for i in range(120)]
        fl = macd_flags(closes)
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas 없음")
        s = pd.Series([float(c) for c in closes])
        m = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
        sig = m.ewm(span=9, adjust=False).mean()
        self.assertAlmostEqual(float(fl[-1][0]), m.iloc[-1], places=9)
        self.assertAlmostEqual(float(fl[-1][1]), sig.iloc[-1], places=9)
        self.assertEqual([x[2] for x in fl], list(m > sig))


# ---------------------------------------------------------------------------------------------
def wave(n=300, last=date(2026, 11, 10)):
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    return [(x.strftime("%Y%m%d"), Decimal(f"{30 + 2 * math.sin(i / 9) + i * 0.003:.4f}")) for i, x in enumerate(days)]


WAVE_START = wave()[0][0]


def ssc(shares=0, avg="0", history_start=WAVE_START, **params):
    return {**CFG, "enabled": True, "history_start": history_start,
            "initial_position": {"shares": shares, "avg_cost": avg}, "params": {**CFG["params"], **params}}


class SIO(FakeIO):
    def __init__(self, closes, **kw):
        kw.setdefault("ask", "30.00"); kw.setdefault("last", "30.00"); kw.setdefault("cash", "5000"); kw.setdefault("qty", 0)
        super().__init__(**kw)
        self.closes, self.trend_calls = closes, 0

    def trend(self, strategy):
        self.trend_calls += 1
        return None if self.closes is None else {"previous_close": self.closes[-1][1], "closes": self.closes}


class SchdEngine(Base):
    def go(self, s, io, now, live=False):
        return run_strategy(load_strategy("schd", s), s, G, self.db, QSession(1), io, now, live=live,
                            transport=FakeTransport(), arm_token=ARM if live else None)

    def expect(self, closes, filled=(), start=WAVE_START, start_on="golden_cross"):
        days, cl = [d for d, _ in closes], [c for _, c in closes]
        fl = macd_flags(cl)
        return replay(days, fl, start, lambda d: d in set(filled), start_on=start_on,
                      below_zero=zero_flags(days, cl, fl, "daily_or_weekly"), zero_mode="add")

    def test_config_template_matches_user_rules(self):
        p = CFG["params"]
        self.assertEqual((p["golden_qty"], p["golden_tail_qty"], p["dead_qty"], p["dead_tail_qty"], p["start_on"],
                          p["dead_zero_filter"], p["dead_zero_mode"]),
                         ([8, 4, 2, 1, 1, 1, 1, 1], 0, [1, 2, 4, 8], 0, "golden_cross", "daily_or_weekly", "add"))

    def test_open_order_qty_matches_replay_and_price_is_ask_x_1_03(self):
        cl = wave()
        exp = self.expect(cl)
        self.assertTrue(exp["started"] and exp["next_qty"] > 0, exp)
        rep = self.go(ssc(), SIO(cl), at(9, 31))
        o = {x["slot"]: x for x in rep["orders"]}["O"]
        self.assertEqual((o["type"], o["qty"], o["price"]), ("LIMIT", exp["next_qty"], "30.90"))
        sig = rep["signals"][0]
        self.assertEqual((sig["round"], sig["qty_today"]), (exp["n"], exp["next_qty"]))

    def test_journal_fill_changes_round(self):
        cl = wave()
        miss = self.expect(cl)
        i = next(k for k, (d, e, n, q) in enumerate(miss["log"]) if e.startswith("CLOSE") and q > 0)
        close_day, qty = miss["log"][i][0], miss["log"][i][3]
        days = [d for d, _ in cl]
        fill_day = days[days.index(close_day) + 1]
        journal.initialize(self.db)
        k = journal.reserve(self.db, strategy_id="schd", symbol="SCHD", trading_day=fill_day,
                            plan=OrderPlan("O", "BUY", qty, "LIMIT", Decimal("30.00"), ""))
        journal.claim_send(self.db, k)
        journal.set_state(self.db, k, "ACKED", broker_order_no="000000555", expect=("UNKNOWN",))
        journal.set_meta(self.db, k, fill_price="30.00")
        journal.set_state(self.db, k, "FILLED", filled_qty=qty)
        exp = self.expect(cl, filled=[fill_day])
        self.assertNotEqual(exp["log"], miss["log"])            # 체결 1건이 회차 계산을 바꿈
        rep = self.go(ssc(), SIO(cl, qty=qty), at(9, 31))
        self.assertEqual(rep["status"], "OK", rep)
        self.assertEqual(rep["signals"][0]["round"], exp["n"])
        o = {x["slot"]: x for x in rep["orders"]}.get("O")
        self.assertEqual(o["qty"] if o else 0, exp["next_qty"])

    def test_long_running_data_window_starts_from_first_cross_in_data(self):
        cl = wave()
        exp = self.expect(cl, start=cl[0][0], start_on="any_cross")
        rep = self.go(ssc(history_start="20200101"), SIO(cl), at(9, 31))
        self.assertEqual(rep["signals"][0]["round"], exp["n"])

    def test_no_trend_fetch_or_order_outside_open_window(self):
        io = SIO(wave())
        rep = self.go(ssc(), io, at(10, 0))
        self.assertEqual(io.trend_calls, 0)
        self.assertEqual(rep["orders"], [])

    def test_waiting_for_first_golden_cross(self):
        rep = self.go(ssc(history_start="20261110"), SIO(wave()), at(9, 31))
        self.assertEqual(rep["orders"], [])
        self.assertEqual(rep["signals"][0]["signal"], "SCHD_WAIT_FIRST_GOLDEN_CROSS")

    def test_trend_unavailable_means_no_order(self):
        rep = self.go(ssc(), SIO(None), at(9, 31))
        self.assertEqual(rep["orders"], [])
        self.assertEqual(rep["signals"][0]["signal"], "SCHD_TREND_DATA_UNAVAILABLE")

    def test_trend_including_today_is_blocked(self):
        cl = wave() + [("20261111", Decimal("31"))]
        with self.assertRaises(Blocked):
            self.go(ssc(), SIO(cl), at(9, 31))

    def test_bad_settings_blocked(self):
        for bad in ({"golden_qty": [16, "8"]}, {"golden_tail_qty": "1"}, {"start_on": "golden"},
                    {"dead_zero_filter": "weekly_only"}, {"dead_zero_mode": "max"}):
            with self.assertRaises(Blocked):
                self.go(ssc(**bad), SIO(wave()), at(9, 31))

    def test_compute_trend_exposes_closes_oldest_first(self):
        rows = [{"dt": d, "cur_prc": str(c)} for d, c in reversed(wave(120))]
        tr = compute_trend(rows, date(2026, 11, 11))
        self.assertEqual(tr["closes"][-1][0], "20261110")
        self.assertEqual(len(tr["closes"]), 120)
        self.assertTrue(tr["closes"][0][0] < tr["closes"][-1][0])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------------------------
class SchdMorningReport(Base):
    """NQ30 morning_report 와 같은 구조의 SCHD 아침 리포트 (읽기 전용)."""

    def build(self, history_start="20261110", cash="1000"):
        import qt.schd_morning as m
        from qt.core.common import NY
        from qt.core.types import Snapshot
        from datetime import datetime as dt
        cl = wave()
        krows = [{"dt": d, "cur_prc": str(c)} for d, c in cl]

        class IO:
            def _cli(self, *a, **k):
                return {"result_list": list(reversed(krows))}

            def snapshot(self, st, sc_):
                return Snapshot(0, 0, None, 0, Decimal(cash), Decimal("30.10"), Decimal("30.05"),
                                "20261110", "20261110", Decimal("30.08"))

            def orders(self, st):
                return []

        class Sess:
            def last_session_on_or_before(self, d):
                while d.weekday() >= 5:
                    d -= timedelta(days=1)
                return d

            def next_session(self, d):
                x = date.fromisoformat(d) + timedelta(days=1)
                while x.weekday() >= 5:
                    x += timedelta(days=1)
                return x.isoformat()

        cfgp = Path(self._td.name) / "cfg.json"
        cfgp.write_text(json.dumps({"global": {"journal_path": str(self.db), "stop_file": str(Path(self._td.name) / "STOP"),
                                               "arm_file": str(Path(self._td.name) / "arm.txt")},
                                    "strategies": {"schd": {**CFG, "history_start": history_start}}}))
        return m.build_report(cfgp, now_ny=dt(2026, 11, 10, 18, 10, tzinfo=NY), io=IO(), sess=Sess())

    def test_sections_match_nq30_structure(self):
        subject, body, live = self.build(history_start=WAVE_START)
        self.assertTrue(subject.startswith("[SCHD] 오늘 밤 매매 예정 2026-11-10") or subject.startswith("[SCHD] 오늘 밤 매수 없음 2026-11-10"))
        first = body.splitlines()[0]
        self.assertTrue(("시초가 매수" in first) == ("매매 예정" in subject))           # 제목과 첫 줄이 서로 맞아야 함
        for sec in ("기준: 뉴욕 2026-11-10 종가 확정", "실행 모드:", "■ 신호", "■ 오늘 밤 매수 예정", "■ 필요 금액",
                    "■ 오늘 밤 매도 예정 0건", "■ 보유 현황", "■ 최근 주문", "[허용 토큰]"):
            self.assertIn(sec, body)
        self.assertFalse(live)                                        # enabled=false -> 자동 발송 안 함
        cl = wave()
        days, c = [d for d, _ in cl], [x for _, x in cl]
        fl = macd_flags(c)
        exp = replay(days, fl, WAVE_START, lambda d: False, start_on="golden_cross",
                     below_zero=zero_flags(days, c, fl, "daily_or_weekly"), zero_mode="add")
        if exp["next_qty"]:
            self.assertIn(f"{exp['n']}회차 {exp['next_qty']}주", body)
        else:
            self.assertIn("■ 오늘 밤 매수 예정 0건", body)

    def test_waiting_and_cash_shortage(self):
        subject, body, _ = self.build(history_start="20261110")
        self.assertIn("첫 골든크로스 대기", subject)
        self.assertTrue(subject.startswith("[SCHD] 오늘 밤 매수 없음"))
        self.assertIn("→ 오늘 밤 매수 주문 없음 (첫 골든크로스 대기)", body.splitlines()[0])
        self.assertIn("없음 (첫 골든크로스 대기)", body)

    def test_report_cycle_text_hook(self):
        s = load_strategy("schd", ssc())
        txt = s.report_cycle_text({"closes": wave()}, [], at(9, 31))
        self.assertTrue(txt.startswith("[회차] "))
        self.assertIn("회차", txt)


# ---------------------------------------------------------------------------------------------
class SchdManualSell(Base):
    """앱에서 직접 판 경우: 장부를 키움 수량/평단에 자동으로 맞추고 자동매수를 계속한다 (NQ30 과 같은 동작)."""
    def sell(self, qty, day="20261105", no="000022222"):
        return {"ord_dt": day, "ord_no": no, "stk_cd": "SCHD", "slby_tp_nm": "매도",
                "ord_qty": str(qty), "cntr_qty": str(qty), "ord_remnq": "0", "cntr_uv": "36.50"}

    def go(self, s, io, now=None):
        return run_strategy(load_strategy("schd", s), s, G, self.db, QSession(1), io, now or at(10, 0), live=False,
                            transport=FakeTransport(), arm_token=None)

    def test_partial_manual_sell_rebases_to_broker(self):
        s = ssc(shares=10, avg="30.00")
        rep = self.go(s, SIO(wave(), qty=7, avg="30.00", rows=[self.sell(3)]))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertIn("수동 매도 감지", rep["notes"][0])
        rb = journal.last_rebase(self.db, "schd")
        self.assertEqual((rb["shares"], rb["avg_cost"]), (7, "30.00"))
        again = self.go(s, SIO(wave(), qty=7, avg="30.00", rows=[self.sell(3)]), at(10, 5))
        self.assertNotEqual(again["status"], "BLOCKED", again)      # 다시 돌려도 정상 (기준점 이후 7주)
        self.assertFalse(again.get("notes"))

    def test_full_manual_sell_also_continues(self):
        rep = self.go(ssc(shares=10, avg="30.00"), SIO(wave(), qty=0, rows=[self.sell(10)]))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertEqual(journal.last_rebase(self.db, "schd")["shares"], 0)

    def test_no_sell_evidence_still_blocks(self):
        rep = self.go(ssc(shares=10, avg="30.00"), SIO(wave(), qty=7, avg="30.00", rows=[self.sell(2)]))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("NO_MATCHING_SELL", rep["reason"])

    def test_option_off_keeps_old_block(self):
        s = {**ssc(shares=10, avg="30.00"), "auto_rebase_manual_sell": False}
        rep = self.go(s, SIO(wave(), qty=7, avg="30.00", rows=[self.sell(3)]))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("BROKER_LEDGER_QTY_MISMATCH", rep["reason"])

    def test_manual_buy_still_blocks(self):
        rep = self.go(ssc(shares=10, avg="30.00"), SIO(wave(), qty=12, avg="30.00"))
        self.assertEqual(rep["status"], "BLOCKED")

    def test_round_unaffected_by_manual_sell(self):
        cl = wave()
        s = ssc(shares=10, avg="30.00")
        base = self.go(s, SIO(cl, qty=10, avg="30.00"), at(9, 31))
        self.db.unlink()
        after = self.go(s, SIO(cl, qty=7, avg="30.00", rows=[self.sell(3)]), at(9, 31))
        self.assertEqual(base["signals"][0].get("round"), after["signals"][0].get("round"))   # 회차는 매도와 무관


# ---------------------------------------------------------------------------------------------
class TransferIn(Base):
    """다른 증권사에서 옮겨 온 주식(입고): 설정 transfer_in 에 적어 두면 첫 실행 때 장부를 키움 값으로 맞춤."""
    T = [{"id": "20261117_other_broker", "shares": 14}]

    def go(self, s, io, now=None):
        return run_strategy(load_strategy("schd", s), s, G, self.db, QSession(1), io, now or at(10, 0), live=False,
                            transport=FakeTransport(), arm_token=None)

    def test_transfer_applied_once_with_broker_avg(self):
        s = {**ssc(shares=1, avg="36.355"), "transfer_in": self.T}
        rep = self.go(s, SIO(wave(), qty=15, avg="35.80"))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertIn("입고 반영", rep["notes"][0])
        rb = journal.last_rebase(self.db, "schd")
        self.assertEqual((rb["shares"], rb["avg_cost"], rb["reason"]), (15, "35.80", "transfer_in:20261117_other_broker"))
        again = self.go(s, SIO(wave(), qty=15, avg="35.80"), at(10, 5))
        self.assertNotEqual(again["status"], "BLOCKED", again)
        self.assertFalse(again.get("notes"))                       # 한 번만 반영

    def test_transfer_not_arrived_yet_is_fine(self):
        s = {**ssc(shares=1, avg="36.355"), "transfer_in": self.T}
        rep = self.go(s, SIO(wave(), qty=1, avg="36.355"))
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertIsNone(journal.last_rebase(self.db, "schd"))    # 아직 대기

    def test_qty_mismatch_blocks(self):
        s = {**ssc(shares=1, avg="36.355"), "transfer_in": self.T}
        rep = self.go(s, SIO(wave(), qty=13, avg="35.80"))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("TRANSFER_IN_QTY_MISMATCH", rep["reason"])

    def test_increase_without_transfer_config_still_blocks(self):
        rep = self.go(ssc(shares=1, avg="36.355"), SIO(wave(), qty=15, avg="35.80"))
        self.assertEqual(rep["status"], "BLOCKED")
        self.assertIn("BROKER_LEDGER_QTY_MISMATCH", rep["reason"])

    def test_bad_config_blocks(self):
        s = {**ssc(shares=1, avg="36.355"), "transfer_in": [{"id": "x", "shares": "14"}]}
        rep = self.go(s, SIO(wave(), qty=15, avg="35.80"))
        self.assertEqual(rep["status"], "BLOCKED")

    def test_qqqm_transfer_uses_same_engine(self):
        from qt.tests.test_core import qqqm, sc as qsc
        s = {**qsc(shares=1), "transfer_in": [{"id": "20261117_other_broker", "shares": 2}]}
        rep = run_strategy(qqqm(), s, G, self.db, QSession(1), FakeIO(qty=3, avg="280.00"), at(10, 0), live=False,
                           transport=FakeTransport(), arm_token=None)
        self.assertNotEqual(rep["status"], "BLOCKED", rep)
        self.assertEqual(journal.last_rebase(self.db, "qqqm")["shares"], 3)
