"""[k2 2026-12-05] schd_qld_noexit 백테스트: 전량 청산(X) 있음 vs 없음 (주문 없음, 실매매 미적용).
실매매 규칙과 같게: MACD(12,26,9) 전일 MACD>시그널인 날만 A·B 매수, 회차는 거래일마다 계속 셈(데드크로스 날도),
20회 사이클, A=종가 LOC(한도 종가x1.10 -> 종가 체결), B=2회차부터 평단-$1 지정가(저가<=가격이면 체결, 시가가 더 낮으면 시가),
익절 평단 x1.30 에 보유 20%(내림, 5주 이상, 사이클당 1회, 익절 체결일엔 그날 매수 없음), 수수료 0.25%,
주문 1건 = 30만원/1400 = $214.29 안의 최대 주수.
청산 있음 = EMA20>EMA60 이고 종가<EMA20 이면 종가x0.97 로 전량 매도(그날 매수 없음, 회차는 계속).
사용: cd ~/stock_quant && python3 -m qt.bt.bt_schd_noexit   (먼저 python3 qt/bt/dl_daily.py SCHD NYSE)"""
import sys
from datetime import date
from pathlib import Path
from qt.backtest import load_bars
from qt.bt.bt_tp_sweep import adjust_splits

FEE = 0.0025
KRW = 1400


def ema_list(v, n):
    a, out, e = 2 / (n + 1), [], None
    for x in v:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def run(bars, start, end, budget, exit_on, tp=1.30, cyc=20, xmult=0.97, gate=True):
    c_all = [float(b["c"]) for b in bars]
    e20, e60 = ema_list(c_all, 20), ema_list(c_all, 60)
    macd = [a - b for a, b in zip(ema_list(c_all, 12), ema_list(c_all, 26))]
    sig = ema_list(macd, 9)
    sh, cost, real, peak_cost = 0, 0.0, 0.0, 0.0
    day1 = None; n_sess = 0; tp_cycle = -1
    cnt = dict(A=0, B=0, S=0, X=0, wait=0)
    rows, worst = [], 0.0
    for i, b in enumerate(bars):
        d = b["d"]
        if d < start or d > end:
            continue
        o, h, l, c = (float(b[k]) for k in "ohlc")
        ok = (not gate) or (i > 0 and macd[i - 1] > sig[i - 1])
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
        if exit_on and sh >= 1 and e20[i] > e60[i] and c < e20[i]:
            px = c * xmult
            real += px * sh * (1 - FEE) - cost
            sh, cost = 0, 0.0; exited = True; cnt["X"] += 1
        if not s_fill and not exited:
            if ok:
                q = int(budget // round(c * 1.10, 2))
                if q >= 1:
                    sh += q; cost += c * q * (1 + FEE); cnt["A"] += 1
                    if day1 is None:
                        day1 = d
            else:
                cnt["wait"] += 1
        if day1 is not None:
            n_sess += 1
        peak_cost = max(peak_cost, cost)
        worst = min(worst, sh * c - cost)
        rows.append((d, real + sh * c - cost))
    pnl = rows[-1][1]
    pk, mdd = float("-inf"), 0.0
    for _, p_ in rows:
        pk = max(pk, p_); mdd = max(mdd, pk - p_)
    first = next(b for b in bars if b["d"] >= start); last = [b for b in bars if b["d"] <= end][-1]
    return dict(pnl=pnl, mdd=mdd, peak=peak_cost, ret=pnl / peak_cost if peak_cost else 0.0, real=real, cnt=cnt, sh=sh,
                worst=worst, end=rows[-1][0], bh=float(last["c"]) / float(first["c"]) - 1)


if __name__ == "__main__":
    budget = 300000 / KRW
    bars, splits = adjust_splits(load_bars(Path(__file__).resolve().parents[1] / "schd_daily.json"))
    print("분할", [(str(d), str(m)) for d, m in splits], "| 데이터", bars[0]["d"], "~", bars[-1]["d"], f"| 주문1건 ${budget:.2f} (30만원)")
    for lab, s, e in (("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026", date(2026, 1, 1), date(2026, 12, 31)),
                      ("25+26", date(2025, 1, 1), date(2026, 12, 31))):
        print("==", lab)
        for name, x in (("청산 있음", True), ("청산 없음(현재)", False)):
            r = run(bars, s, e, budget, x)
            print(f"{name:12s} 손익${r['pnl']:7.0f}({r['pnl']*KRW:,.0f}원) 최대투입${r['peak']:6.0f} 수익률{r['ret']*100:6.1f}% "
                  f"MDD${r['mdd']:5.0f}({r['mdd']*KRW:,.0f}원) 최악평가손${r['worst']:6.0f} 실현${r['real']:6.0f} "
                  f"A{r['cnt']['A']} B{r['cnt']['B']} 익절{r['cnt']['S']} 청산{r['cnt']['X']} 대기{r['cnt']['wait']} 끝보유{r['sh']}주 | 그냥보유 {r['bh']*100:.1f}%")
