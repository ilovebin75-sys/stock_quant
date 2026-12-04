"""nvda_qld (현재: QLD 규칙 + EMA 청산 X) 와 nvda_qld_new 비교 백테스트 (주문 없음, 실매매 미적용).
new: MACD(12,26,9) 골든크로스(전일 종가 기준 MACD>시그널) 구간에서만 A/B 매수. 데드크로스인 날은 매수 없음 + 회차도 늘지 않음(익절은 그대로 가능).
     청산: 마감 10분 전(종가로 근사) 현재가 < 평균매수가 이면 주문 전부 취소 + 전량 청산(종가x0.97), 다음 거래일부터 1회차로 새로 시작(EMA 청산 X 는 쓰지 않음).
공통: 20회 사이클, A=종가 LOC(주문가 종가x1.10 -> 종가 체결), B=2회차부터 평단-$1 지정가(저가<=가격이면 체결), 익절 평단x1.30 에 보유 20%(내림, 5주 이상, 사이클당 1회),
      익절 체결일엔 그날 A 없음, 수수료 0.25%. 주문 1건은 budget_usd 안의 최대 주수.
사용: python -m qt.bt.bt_nvda_qld_new [budget_usd=250]"""
import sys
from datetime import date
from pathlib import Path
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits

FEE = 0.0025


def ema_list(v, n):
    a, out, e = 2 / (n + 1), [], None
    for x in v:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def run(bars, start, end, budget, mode, tp=1.30, cyc=20, xmult=0.97):
    """mode: 'cur' = 현재(EMA 청산 X) · 'cur_noX' = 청산 없음 · 'new' = MACD 구간 매수 + 평단 아래 청산 · 'new_macd' = new 에서 청산만 뺌 · 'cur_macd' = 현재 + MACD 구간"""
    c_all = [float(b["c"]) for b in bars]
    e20, e60 = ema_list(c_all, 20), ema_list(c_all, 60)
    macd = [a - b for a, b in zip(ema_list(c_all, 12), ema_list(c_all, 26))]
    sig = ema_list(macd, 9)
    use_macd = mode in ("new", "new_macd", "cur_macd", "cur_macd_clk")
    ex_ema = mode in ("cur", "cur_macd", "cur_macd_clk")
    ex_avg = mode == "new"
    sh, cost, real, peak_cost = 0, 0.0, 0.0, 0.0
    day1 = None; n_sess = 0; tp_cycle = -1
    cnt = dict(A=0, B=0, S=0, X=0, wait=0)
    rows = []
    for i, b in enumerate(bars):
        d = b["d"]
        if d < start or d > end:
            continue
        o, h, l, c = (float(b[k]) for k in "ohlc")
        ok = (not use_macd) or (i > 0 and macd[i - 1] > sig[i - 1])
        cyc_no = None if day1 is None else n_sess // cyc
        cday = None if day1 is None else n_sess % cyc + 1
        s_fill = False
        if sh >= 5 and cyc_no is not None and tp_cycle != cyc_no:
            tgt = round(cost / sh * tp, 2); q = int(sh * 0.2)
            if q >= 1 and h >= tgt:
                px = max(tgt, o); avg = cost / sh
                real += px * q * (1 - FEE) - avg * q
                cost -= avg * q; sh -= q; tp_cycle = cyc_no; s_fill = True; cnt["S"] += 1
        if ok and not s_fill and cday is not None and cday >= 2 and sh >= 1:
            bp = round(cost / sh - 1.0, 2); q = int(budget // bp) if bp > 0 else 0
            if q >= 1 and l <= bp:
                px = min(bp, o); sh += q; cost += px * q * (1 + FEE); cnt["B"] += 1
        exited = False
        if sh >= 1 and ((ex_ema and e20[i] > e60[i] and c < e20[i]) or (ex_avg and c < cost / sh)):
            px = c * xmult
            real += px * sh * (1 - FEE) - cost
            sh, cost = 0, 0.0; exited = True; cnt["X"] += 1
            if ex_avg:                       # new: 다음 거래일부터 1회차로 새로 시작
                day1 = None; n_sess = 0; tp_cycle = -1
        counted = False
        if not s_fill and not exited:
            if ok:
                q = int(budget // round(c * 1.10, 2))
                if q >= 1:
                    sh += q; cost += c * q * (1 + FEE); cnt["A"] += 1
                    if day1 is None:
                        day1 = d
            else:
                cnt["wait"] += 1
        if day1 is not None and not (use_macd and not ok and mode != "cur_macd_clk"):
            n_sess += 1                      # 데드크로스인 날은 회차가 늘지 않는다
        peak_cost = max(peak_cost, cost)
        rows.append((d, real + sh * c - cost, cost, sh * c))
    pnl = rows[-1][1]
    pk, mdd = float("-inf"), 0.0
    for _, p_, _, _ in rows:
        pk = max(pk, p_); mdd = max(mdd, pk - p_)
    first = next(b for b in bars if b["d"] >= start); last = [b for b in bars if b["d"] <= end][-1]
    return dict(pnl=pnl, mdd=mdd, peak=peak_cost, ret=pnl / peak_cost if peak_cost else 0.0, real=real, cnt=cnt, sh=sh, avg=(cost / sh if sh else 0),
                end=rows[-1][0], bh=float(last["c"]) / float(first["c"]) - 1)


MODES = (("현재(EMA청산X)", "cur"), ("현재-청산없음", "cur_noX"), ("new(MACD구간+평단아래청산)", "new"),
         ("new-청산뺌(MACD구간만)", "new_macd"), ("현재+MACD구간", "cur_macd"), ("현재+MACD구간(회차는 계속 셈=실제 구현)", "cur_macd_clk"))

if __name__ == "__main__":
    budget = float(sys.argv[1]) if len(sys.argv) > 1 else 250
    bars, splits = adjust_splits(load_bars(Path(__file__).resolve().parents[1] / "nvda_daily.json"))
    print("분할", [(str(d), str(m)) for d, m in splits], "| 데이터", bars[0]["d"], "~", bars[-1]["d"], "| 주문1건 한도 $", budget)
    for lab, s, e in (("전체(2022-12~)", date(2022, 12, 1), date(2026, 12, 31)), ("2023", date(2023, 1, 1), date(2023, 12, 31)),
                      ("2024", date(2024, 1, 1), date(2024, 12, 31)), ("2025", date(2025, 1, 1), date(2025, 12, 31)),
                      ("2026", date(2026, 1, 1), date(2026, 12, 31))):
        print("==", lab)
        for name, m in MODES:
            r = run(bars, s, e, budget, m)
            print(f"{name:22s} 손익${r['pnl']:8.0f} 최대투입${r['peak']:7.0f} 수익률{r['ret']*100:7.1f}% MDD${r['mdd']:7.0f} 실현${r['real']:8.0f} "
                  f"A{r['cnt']['A']} B{r['cnt']['B']} 익절{r['cnt']['S']} 청산{r['cnt']['X']} 대기{r['cnt']['wait']} 끝보유{r['sh']}주 | 그냥보유 {r['bh']*100:.0f}%")
