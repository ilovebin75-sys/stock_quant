"""백테스트 체결 규칙 테스트 (손으로 만든 일봉)."""
import unittest
from datetime import date, timedelta
from decimal import Decimal as D

from qt.backtest import simulate, xirr


def bar(i, o, h, l, c, start=date(2026, 1, 5)):
    d = start + timedelta(days=i)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return {"d": d, "o": D(str(o)), "h": D(str(h)), "l": D(str(l)), "c": D(str(c))}


def series(spec):
    out, d = [], date(2026, 1, 5)
    for o, h, l, c in spec:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append({"d": d, "o": D(str(o)), "h": D(str(h)), "l": D(str(l)), "c": D(str(c))})
        d += timedelta(days=1)
    return out


class BacktestTests(unittest.TestCase):
    FLAT = (100, 100, 100, 100)

    def test_day1_is_a_only_and_buy_limit_fills_at_limit_from_day2(self):
        # 1일차: 시드 1주 @시가 100, B 없음, A 는 종가 100 체결 -> 평균 100. 2일차: B 지정가 99, 저가 98 <= 99 이므로 99 체결, A 100.5
        r = simulate(series([self.FLAT, (100, 101, 98, 100.5)]), init_shares=1)
        self.assertEqual(r["counts"], {"A": 2, "B": 1, "S": 0})
        self.assertEqual(r["final_shares"], 4)
        self.assertEqual(r["rows"][0]["net_in"], D("200"))                                  # 1일차: 시드 100 + A 100 (B 없음)
        self.assertEqual(r["rows"][1]["net_in"], D("200") + D("99") + D("100.5"))

    def test_buy_limit_not_filled_when_low_above_limit_or_haircut(self):
        r = simulate(series([self.FLAT, (100, 101, 99.5, 100.5)]), init_shares=1)
        self.assertEqual(r["counts"]["B"], 0)
        r2 = simulate(series([self.FLAT, (100, 101, 98.99, 100.5)]), init_shares=1)         # 저가 98.99 <= 99 체결
        self.assertEqual(r2["counts"]["B"], 1)
        r3 = simulate(series([self.FLAT, (100, 101, 99.0, 100.5)]), init_shares=1, haircut=D("0.01"))  # 딱 닿기만 하면 보수 옵션에서 미체결
        self.assertEqual(r3["counts"]["B"], 0)

    def test_gap_down_open_below_limit_fills_at_open(self):
        r = simulate(series([self.FLAT, (95, 96, 94, 95.5)]), init_shares=1)
        b = [x for x in r["flows"] if x[1] < 0]
        self.assertIn(D("-95"), [x[1] for x in b])                                        # 시가 95 <= B 지정가 이하면 시가 체결

    def test_sell_limit_fills_at_limit_when_high_reaches_it(self):
        # 시드 평균 100, S 지정가 125 (5주 보유: 20% 내림 = 1주). 첫날 고가 100 이면 미체결, 둘째날 시가 118 < 125 <= 고가 130 이면 125 에 1주 매도
        r = simulate(series([(100, 100, 100, 100), (118, 130, 117, 128)]), init_shares=5, slots=("S",))
        self.assertEqual((r["counts"]["S"], r["final_shares"], r["realized"]), (1, 4, D("25")))
    def test_sell_limit_gap_up_fills_at_open(self):
        # 둘째날 시가 130 >= 125 이면 지정가보다 유리한 시가 130 에 체결
        r = simulate(series([(100, 100, 100, 100), (130, 135, 129, 133)]), init_shares=5, slots=("S",))
        self.assertEqual((r["counts"]["S"], r["realized"]), (1, D("30")))
    def test_sell_not_filled_below_limit(self):
        r = simulate(series([(100, 100, 100, 100), (118, 124.99, 117, 120)]), init_shares=5, slots=("S",))
        self.assertEqual(r["counts"]["S"], 0)
    def test_a_only_has_no_b_or_s(self):
        r = simulate(series([(100, 101, 90, 95)] * 5), init_shares=1, slots=("A",))
        self.assertEqual(r["counts"], {"A": 5, "B": 0, "S": 0})
        self.assertEqual(r["final_shares"], 6)

    def test_take_profit_sells_20_percent_of_holdings_and_nothing_below_5_shares(self):
        # 시드 10주 @100 -> S 지정가 125, 고가 130 에 닿으면 보유의 20% = 2주를 125 에 매도 (추세 데이터/90봉 불필요)
        r = simulate(series([(100, 130, 100, 128)]), init_shares=10, slots=("S",))
        sells = [x for x in r["trades"] if x["side"] == "SELL"]
        self.assertEqual((len(sells), sells[0]["qty"], sells[0]["px"], r["final_shares"]), (1, 2, D("125.00"), 8))
        small = simulate(series([(100, 130, 100, 128)]), init_shares=4, slots=("S",))
        self.assertEqual((small["counts"]["S"], small["final_shares"]), (0, 4))             # 4주의 20% 는 1주 미만: 익절 없음
        five = simulate(series([(100, 130, 100, 128)]), init_shares=5, slots=("S",))
        self.assertEqual((five["counts"]["S"], five["final_shares"]), (1, 4))              # 5주부터 1주
    def test_two_share_orders_and_notional_cap(self):
        from qt.backtest import default_strategy
        st = default_strategy({"params": {"a_qty": 2, "b_qty": 2}})
        days = [self.FLAT, (100, 101, 98, 100.5)]
        r = simulate(series(days), st, init_shares=1)
        self.assertEqual(r["counts"], {"A": 2, "B": 1, "S": 0})
        self.assertEqual(r["final_shares"], 1 + 2 + 2 + 2)                                 # 시드 1 + 1일차 A 2 + 2일차 B 2 + A 2
        capped = simulate(series(days), st, init_shares=1, max_notional=D("150"))
        self.assertEqual((capped["counts"]["A"], capped["counts"]["B"]), (0, 0))           # 2 x ~99 > 150 이라 둘 다 안 나감
        self.assertEqual(capped["skipped_by_cap"], {"A": 2, "B": 1})

    def test_take_profit_does_not_reset_cycle_and_only_once_per_cycle(self):
        # 시드 평균 100, S 지정가 125. 2일차에 익절 체결 -> 회차는 계속 진행(3일차는 3회차라 B 가능), 같은 사이클에 다시 익절 없음
        spec = [self.FLAT, (118, 130, 117, 128), (120, 121, 80, 100), (150, 160, 149, 155)]
        r = simulate(series(spec), init_shares=1)
        self.assertEqual(r["counts"]["S"], 1)                                              # 4일차는 고가 160 으로 지정가에 닿아도 이미 익절함
        days = [x["d"] for x in series(spec)]
        b_days = [x["date"] for x in r["trades"] if x["slot"] == "B"]
        self.assertIn(days[2], b_days)                                                     # 익절 다음 날에도 B 가능(회차 초기화 없음)

    def test_cycle_rolls_over_at_41st_day_and_take_profit_chance_returns(self):
        # 40회 순환: 41번째 날은 새 1회차라 B 없음, 42번째 날은 B 가능. 새 사이클에는 익절 기회가 다시 생김
        flat = [(100, 100, 100, 100)] * 40 + [(100, 100, 90, 100), (100, 100, 90, 100)]
        r = simulate(series(flat), init_shares=1)
        d = [x["d"] for x in series(flat)]
        b = [x["date"] for x in r["trades"] if x["slot"] == "B"]
        self.assertNotIn(d[40], b)
        self.assertIn(d[41], b)
        spec = [(100, 126, 100, 126)] + [(130, 131, 129, 130)] * 39 + [(130, 131, 129, 130)] * 3
        r2 = simulate(series(spec), init_shares=10, slots=("S",))                          # 보유 10주: 20% = 2주, 이후 8주에서 1주
        sells = [x["date"] for x in r2["trades"] if x["side"] == "SELL"]
        days2 = [x["d"] for x in series(spec)]
        self.assertEqual(sells[0], days2[0])                                               # 1사이클 첫 익절
        self.assertIn(days2[40], sells)                                                    # 41번째 거래일(새 사이클) 에 다시 익절 가능
        self.assertEqual(len([x for x in sells if x in days2[1:40]]), 0)                   # 같은 사이클의 나머지 날은 익절 없음

    def test_no_buys_after_take_profit_fill_on_the_same_day(self):
        # 둘째 날 익절 체결(시드 5주 평균 100, S 125) -> 그날 장 마감 A 없음. 셋째 날부터 A 재개
        r = simulate(series([self.FLAT, (118, 130, 117, 128), (120, 121, 119, 120)]), init_shares=5)
        a_days = [x["date"] for x in r["trades"] if x["slot"] == "A"]
        days = [x["d"] for x in series([self.FLAT, (118, 130, 117, 128), (120, 121, 119, 120)])]
        self.assertIn(days[0], a_days)
        self.assertNotIn(days[1], a_days)                                                  # 익절 체결일
        self.assertIn(days[2], a_days)                                                     # 다음 거래일 재개

    def test_xirr(self):
        d0 = date(2026, 1, 1)
        self.assertAlmostEqual(xirr([(d0, D("-100")), (d0 + timedelta(days=365), D("110"))]), 0.10, places=3)
        self.assertIsNone(xirr([(d0, D("-100")), (d0, D("-5"))]))


class LeveragedStrategiesBacktestTests(unittest.TestCase):
    """QLD / TQQQ 전략을 일봉으로 돌릴 때의 핵심 규칙 (설정은 패키지 기본값 template_config.json)."""
    CFG = str(__import__("pathlib").Path(__file__).resolve().parent / "template_config.json")

    def strat(self, name, **kw):
        from qt.backtest import build_strategy
        return build_strategy(name, self.CFG, **kw)[0]

    def test_qld_first_entry_needs_macd_above_signal_and_rsi_50_55_and_is_a_only_5_shares(self):
        flat = [(100, 100, 100, 100)] * 60                                                 # 변화 없음: RSI=50 이지만 MACD==시그널 -> 진입 안 함
        r0 = simulate(series(flat), self.strat("qld"), init_shares=0)
        self.assertEqual((r0["counts"], r0["first_buy"]), ({"A": 0, "B": 0, "S": 0}, None))
        zig = [(100 + (1 if i % 2 else 0),) * 4 for i in range(60)]                        # 등락 반복: RSI 범위 + MACD>시그널 이 되는 날부터 진입
        r = simulate(series(zig), self.strat("qld"), init_shares=0)
        buys = [x for x in r["trades"] if x["side"] == "BUY"]
        self.assertIsNotNone(r["first_buy"])
        self.assertEqual(buys[0]["date"], r["first_buy"])
        self.assertEqual((buys[0]["slot"], buys[0]["qty"]), ("A", 5))
        up = [(100 + i, 100 + i, 100 + i, 100 + i) for i in range(60)]                     # 계속 상승: RSI 100 -> 범위 밖
        r2 = simulate(series(up), self.strat("qld"), init_shares=0)
        self.assertEqual((r2["counts"], r2["first_buy"]), ({"A": 0, "B": 0, "S": 0}, None))

    def test_qld_cycle_is_20_days(self):
        # 시드 보유로 시작하면 첫 진입 조건 없이 첫 봉이 1회차. 인덱스 19 = 20회차(B 가능), 20 = 새 1회차(B 없음), 21 = 2회차(B 가능)
        spec = [(100, 100, 100, 100)] * 19 + [(100, 100, 90, 100)] * 3                     # 마지막 3봉은 저가 90 -> B(평단-1) 체결 가능
        r = simulate(series(spec), self.strat("qld"), init_shares=5)
        days = [x["d"] for x in series(spec)]
        b_days = [x["date"] for x in r["trades"] if x["slot"] == "B"]
        self.assertIn(days[19], b_days)                                                    # 20회차
        self.assertNotIn(days[20], b_days)                                                 # 20회 다음날 = 새 1회차: A 만
        self.assertIn(days[21], b_days)                                                    # 2회차: B 가능

    def test_tqqq_take_profit_sells_all_and_next_day_restarts_without_rsi(self):
        flat = [(100, 100, 100, 100)] * 20
        spec = flat + [(100, 115, 100, 114)] + [(100, 100, 100, 100)] * 3
        r = simulate(series(spec), self.strat("tqqq"), init_shares=8)                       # 시드 8주: 첫 진입 조건(MACD+RSI)은 따로 검증
        days = [x["d"] for x in series(spec)]
        sells = [x for x in r["trades"] if x["side"] == "SELL"]
        self.assertEqual((len(sells), sells[0]["px"], sells[0]["shares_after"]), (1, D("112.00"), 0))   # 평단 x 1.12 에 전량
        self.assertEqual(sells[0]["date"], days[20])
        a_days = {x["date"]: x["qty"] for x in r["trades"] if x["slot"] == "A"}
        self.assertNotIn(days[20], a_days)                                                  # 익절 체결일: 매수 없음
        self.assertEqual(a_days[days[21]], 8)                                               # 다음 거래일 새 1회차: A 8주(조건 없음)
        self.assertEqual(len([x for x in r["trades"] if x["slot"] == "B"]), 0)

    def test_tqqq_first_entry_needs_macd_above_signal_and_rsi_50_60(self):
        flat = [(100, 100, 100, 100)] * 45                                                  # 변화 없음: RSI 50 이지만 MACD = 시그널 -> 진입 없음
        r = simulate(series(flat), self.strat("tqqq"), init_shares=0)
        self.assertEqual((r["counts"], r["first_buy"]), ({"A": 0, "B": 0, "S": 0}, None))
        zig = [(100 + (0.5 if i % 2 else 0),) * 4 for i in range(45)]                       # 등락 반복: RSI 50 부근, MACD 가 시그널 위로 올라오는 날 진입
        r2 = simulate(series(zig), self.strat("tqqq"), init_shares=0)
        self.assertIsNotNone(r2["first_buy"])
        up = [(100 + i, 100 + i, 100 + i, 100 + i) for i in range(45)]                      # 계속 상승: RSI 100 -> 범위 밖
        r3 = simulate(series(up), self.strat("tqqq"), init_shares=0)
        self.assertIsNone(r3["first_buy"])

    def test_tqqq_total_cost_cap_blocks_buys(self):
        flat = [(100, 100, 100, 100)] * 40
        full = simulate(series(flat), self.strat("tqqq"), init_shares=8)
        capped = simulate(series(flat), self.strat("tqqq"), init_shares=8, max_total_cost=D("2000"))
        self.assertGreater(full["final_shares"], capped["final_shares"])
        self.assertLessEqual(capped["final_shares"] * 100, 2000)                           # 매입금액 한도 $2,000 을 넘지 않음
        self.assertGreater(capped["skipped_by_total_cap"], 0)

    def test_cli_runs_for_qld_with_template(self):
        import io, json, tempfile
        from contextlib import redirect_stdout
        from qt.backtest import main
        rows = [{"dt": d["d"].strftime("%Y%m%d"), "open_pric": str(d["o"]), "high_pric": str(d["h"]),
                 "low_pric": str(d["l"]), "cur_prc": str(d["c"])} for d in series([(100, 100, 100, 100)] * 40)]
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"result_list": rows[::-1]}, f); f.close()
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["--data", f.name, "--strategy", "qld", "--config", self.CFG])
        out = buf.getvalue()
        self.assertIn("전략 qld(A+B+S)", out)
        self.assertIn("첫 매수일", out)


if __name__ == "__main__":
    unittest.main()
