"""나스닥100 레버리지 전략 비교 백테스트 (qt 보조 스크립트, 주문 없음).

비교: QQQ/QLD/TQQQ 보유, 200일선 추세필터(QLD/TQQQ), 변동성 타기팅(QQQ<->QLD, 추천).

데이터: ~/stock_quant/qld_daily.csv (2010~, 수정주가) 에서 QQQ/TQQQ 일간수익률을 합성,
        ~/stock_quant/data/QQQ.csv (2021-11~) 로 합성 QQQ 를 검증/보정.
실행:  cd ~/stock_quant && python3 -m qt.backtest_trend [--lag 1] [--fee 0.0025] [--out trend_results]

신호는 QQQ 종가(완결 일봉). lag=1 이면 신호 다음 거래일 종가 체결(보수적), lag=0 은 당일 종가(LOC).
비용 = 비중 변화량 합 x fee. 세금(해외주식 양도세 22%)/환율 변동은 미반영.
"""
import argparse
import json
import logging
import os

import numpy as np
import pandas as pd

# 3개월 T-bill 연평균(%) 근사치 — 현금(SGOV) 수익률과 레버리지 ETF 차입비용에 사용
RF = {2010: .14, 2011: .05, 2012: .09, 2013: .06, 2014: .03, 2015: .05, 2016: .32, 2017: .93,
      2018: 1.94, 2019: 2.06, 2020: .36, 2021: .05, 2022: 2.02, 2023: 5.07, 2024: 4.97,
      2025: 4.20, 2026: 3.80}
TD = 252
COLS = ["QQQ", "QLD", "TQQQ", "CASH"]
RECO = "추천: 변동성타기팅 25% 최대2배"


def load(base):
    qld = pd.read_csv(os.path.join(base, "qld_daily.csv"), parse_dates=["Date"]).set_index("Date")["Close"]
    qqq = pd.read_csv(os.path.join(base, "data", "QQQ.csv"), parse_dates=["Date"], encoding="utf-8-sig").set_index("Date")["Close"]
    return qld.sort_index(), qqq.sort_index()


def build_assets(qld, qqq_real):
    r_qld = qld.pct_change().dropna()
    rf = pd.Series([RF.get(d.year, 3.8) / 100 for d in r_qld.index], index=r_qld.index)
    # QLD = 2 x QQQ - (보수 0.95% + 1 x 차입(rf+k)) => QQQ 역산, k 는 실제 QQQ 누적수익과 맞춰 보정
    r_real = qqq_real.pct_change().dropna()
    common = r_qld.index.intersection(r_real.index)
    best = None
    for k in np.arange(-0.01, 0.03, 0.0005):
        r_syn = (r_qld + (0.0095 + rf + k) / TD) / 2
        err = abs(np.log((1 + r_syn.loc[common]).prod() / (1 + r_real.loc[common]).prod()))
        if best is None or err < best[0]:
            best = (err, k)
    k = best[1]
    r_qqq = (r_qld + (0.0095 + rf + k) / TD) / 2
    r_tqqq = 3 * r_qqq - (0.0084 + 2 * (rf + k)) / TD     # TQQQ 합성: 보수 0.84% + 2 x 차입
    r_cash = (rf - 0.0009) / TD                           # SGOV 보수 차감
    check = {
        "spread_k": round(float(k), 4), "overlap_days": int(len(common)),
        "daily_corr": round(float(np.corrcoef(r_qqq.loc[common], r_real.loc[common])[0, 1]), 5),
        "tracking_err_annual": round(float((r_qqq.loc[common] - r_real.loc[common]).std() * np.sqrt(TD)), 4),
        "cum_syn": round(float((1 + r_qqq.loc[common]).prod()), 4),
        "cum_real": round(float((1 + r_real.loc[common]).prod()), 4),
    }
    return pd.DataFrame({"QQQ": r_qqq, "QLD": r_qld, "TQQQ": r_tqqq, "CASH": r_cash}), rf, check


def to_weights(target):
    """목표 자산 문자열 시리즈 -> 비중 DataFrame."""
    target = target.dropna()
    w = pd.DataFrame(0.0, index=target.index, columns=COLS)
    for c in COLS:
        w.loc[target == c, c] = 1.0
    return w


def trend_target(px, sma_len=200, buf=0.03, lev="TQQQ"):
    """200일선 ± 완충 추세필터: 위면 lev, 아래면 CASH."""
    sma = px.rolling(sma_len).mean()
    out, on = [], False
    for p, s in zip(px, sma):
        if np.isnan(s):
            out.append(None)
            continue
        if not on and p > s * (1 + buf):
            on = True
        elif on and p < s * (1 - buf):
            on = False
        out.append(lev if on else "CASH")
    return pd.Series(out, index=px.index)


def exposure_weights(E):
    """나스닥100 목표 노출 E(0~3배) -> QQQ/QLD/TQQQ/CASH 비중 (가장 낮은 레버리지 조합)."""
    e = E.clip(0, 3)
    w = pd.DataFrame(0.0, index=e.index, columns=COLS)
    m1, m2, m3 = e <= 1, (e > 1) & (e <= 2), e > 2
    w.loc[m1, "QQQ"], w.loc[m1, "CASH"] = e[m1], 1 - e[m1]
    w.loc[m2, "QLD"], w.loc[m2, "QQQ"] = e[m2] - 1, 2 - e[m2]
    w.loc[m3, "TQQQ"], w.loc[m3, "QLD"] = e[m3] - 2, 3 - e[m3]
    return w


def vt_exposure(px, tv=0.25, max_lev=2.0, vwin=20, band=0.25, step=0.25):
    """변동성 타기팅: 노출 = min(max_lev, tv / 최근 vwin일 실현변동성). step 단위 반올림,
    현재 노출과 band 이상 차이 날 때만 변경(잦은 매매 방지)."""
    vol = np.log(px).diff().rolling(vwin).std() * np.sqrt(TD)
    raw = (tv / vol).clip(0, max_lev)
    out, cur = [], np.nan
    for e in raw:
        if np.isnan(e):
            out.append(np.nan)
            continue
        if np.isnan(cur) or abs(e - cur) >= band:
            cur = round(e / step) * step
        out.append(cur)
    return pd.Series(out, index=px.index).dropna()


def run_w(assets, W, lag=1, fee=0.0025):
    W = W.shift(lag).dropna()                          # lag 일 뒤 종가에 체결된 비중
    H = W.shift(1).dropna()                            # 체결 다음 날부터 수익
    gross = (H * assets.loc[H.index, COLS]).sum(axis=1)
    turn = W.diff().abs().sum(axis=1).reindex(H.index).fillna(0)
    return gross - turn * fee, H, turn


def stats(r, rf, held=None, turn=None):
    eq = (1 + r).cumprod()
    yrs = len(r) / TD
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    dd = eq / eq.cummax() - 1
    sharpe = (r - rf.reindex(r.index) / TD).mean() / r.std() * np.sqrt(TD)
    annual = (1 + r).groupby(r.index.year).prod() - 1
    roll3 = eq.pct_change(TD * 3).dropna()
    s = {"CAGR": cagr, "MDD": dd.min(), "Vol": r.std() * np.sqrt(TD), "Sharpe": sharpe,
         "Calmar": cagr / abs(dd.min()), "WorstYear": annual.min(), "BestYear": annual.max(),
         "Worst3yCAGR": (1 + roll3.min()) ** (1 / 3) - 1 if len(roll3) else np.nan, "Final_x": eq.iloc[-1],
         "Trades/yr": float((turn > 0).sum() / yrs) if turn is not None else 0.0,
         "AvgLev": float((held * pd.Series({"QQQ": 1, "QLD": 2, "TQQQ": 3, "CASH": 0})).sum(axis=1).mean()) if held is not None else np.nan}
    return s, eq, dd, annual


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.path.expanduser("~/stock_quant"))
    ap.add_argument("--lag", type=int, default=1)
    ap.add_argument("--fee", type=float, default=0.0025)
    ap.add_argument("--out", default="trend_results")
    a = ap.parse_args()
    out = os.path.join(a.base, a.out)
    os.makedirs(out, exist_ok=True)

    qld, qqq_real = load(a.base)
    assets, rf, check = build_assets(qld, qqq_real)
    px = (1 + assets["QQQ"]).cumprod()                  # 합성 QQQ 가격(신호용)
    start = px.index[250]                               # 모든 전략 동일 시작일(지표 준비 후)
    A = assets.loc[start:]

    hold = {c: to_weights(pd.Series(c, index=px.index)) for c in ("QQQ", "QLD", "TQQQ")}
    strat = {
        "QQQ 보유": hold["QQQ"], "QLD 보유": hold["QLD"], "TQQQ 보유": hold["TQQQ"],
        "200일선 TQQQ(완충없음)": to_weights(trend_target(px, 200, 0.0, "TQQQ")),
        "200일선±3% QLD": to_weights(trend_target(px, 200, 0.03, "QLD")),
        "200일선±3% TQQQ": to_weights(trend_target(px, 200, 0.03, "TQQQ")),
        "변동성타기팅 25% 최대3배": exposure_weights(vt_exposure(px, 0.25, 3.0)),
        "변동성타기팅 30% 최대2배": exposure_weights(vt_exposure(px, 0.30, 2.0)),
        RECO: exposure_weights(vt_exposure(px, 0.25, 2.0)),
    }
    rows, curves, annuals = [], {}, {}
    for name, W in strat.items():
        r, H, turn = run_w(A, W.loc[start:], a.lag, a.fee if "보유" not in name else 0)
        s, eq, dd, ann = stats(r, rf, H, turn)
        rows.append({"전략": name, **s})
        curves[name], annuals[name] = eq, ann
    summ = pd.DataFrame(rows).set_index("전략")
    summ.to_csv(os.path.join(out, "summary.csv"), encoding="utf-8-sig")
    pd.DataFrame(annuals).to_csv(os.path.join(out, "annual.csv"), encoding="utf-8-sig")
    pd.DataFrame(curves).to_csv(os.path.join(out, "equity.csv"), encoding="utf-8-sig")

    # 강건성 1: 추천 전략 파라미터 격자 (목표변동성 x 변동성 창 x 리밸런싱 밴드)
    grid = []
    for tv in (0.20, 0.25, 0.30, 0.35):
        for vw in (20, 40, 60):
            for band in (0.10, 0.25, 0.50):
                r, H, turn = run_w(A, exposure_weights(vt_exposure(px, tv, 2.0, vw, band)).loc[start:], a.lag, a.fee)
                s, *_ = stats(r, rf, H, turn)
                grid.append({"tv": tv, "vwin": vw, "band": band, **{k: s[k] for k in ("CAGR", "MDD", "Sharpe", "Calmar", "Trades/yr")}})
    g = pd.DataFrame(grid)
    g.to_csv(os.path.join(out, "grid.csv"), index=False)

    # 강건성 2: 4개 구간 분리 — 추천 vs QQQ 보유
    periods = {}
    W = strat[RECO]
    for s0, s1 in (("2010", "2014"), ("2015", "2018"), ("2019", "2022"), ("2023", "2026")):
        r, *_ = run_w(assets.loc[:f"{s1}-12-31"], W.loc[:f"{s1}-12-31"], a.lag, a.fee)
        r = r.loc[max(pd.Timestamp(f"{s0}-01-01"), start):]
        q = assets["QQQ"].loc[max(pd.Timestamp(f"{s0}-01-01"), start):f"{s1}-12-31"]
        sr, *_ = stats(r, rf)
        sq, *_ = stats(q, rf)
        periods[f"{s0}-{s1}"] = {"추천": {k: sr[k] for k in ("CAGR", "MDD", "Sharpe")}, "QQQ": {k: sq[k] for k in ("CAGR", "MDD", "Sharpe")}}
    # 강건성 3: 체결 지연 / 비용
    sens = {}
    for lag in (0, 1, 2):
        for fee in (0.001, 0.0025, 0.005):
            r, H, turn = run_w(A, W.loc[start:], lag, fee)
            s, *_ = stats(r, rf)
            sens[f"lag{lag}_fee{fee}"] = {k: s[k] for k in ("CAGR", "MDD", "Sharpe")}
    tq_ann = ((1 + assets["TQQQ"]).groupby(assets.index.year).prod() - 1).round(3)

    rep = {"check": check, "start": str(start.date()), "end": str(assets.index[-1].date()), "lag": a.lag, "fee": a.fee,
           "periods": periods, "sensitivity": sens,
           "grid_summary": {"n": len(g), "CAGR_min": g.CAGR.min(), "CAGR_median": g.CAGR.median(), "CAGR_max": g.CAGR.max(),
                            "MDD_worst": g.MDD.min(), "MDD_median": g.MDD.median(), "MDD_best": g.MDD.max(),
                            "Sharpe_min": g.Sharpe.min(), "Sharpe_median": g.Sharpe.median()},
           "synthetic_tqqq_annual": {str(k): float(v) for k, v in tq_ann.items()}}
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1, default=float)

    try:
        import matplotlib
        matplotlib.use("Agg")
        logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
        import matplotlib.pyplot as plt
        from matplotlib import font_manager as fm
        fams = ["AppleGothic"]
        for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
                  "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"):
            if os.path.exists(p):                       # 리눅스에서 실행할 때 한글 글꼴 등록
                fm.fontManager.addfont(p)
                fams.append(fm.FontProperties(fname=p).get_name())
        plt.rcParams["font.family"] = fams + ["DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
        show = ("QQQ 보유", "TQQQ 보유", "200일선±3% TQQQ", RECO)
        colors = ("#7a7a7a", "#d9534f", "#f0ad4e", "#1f6feb")
        fig, ax = plt.subplots(2, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [3, 1.4]})
        for name, c in zip(show, colors):
            eq = curves[name]
            lw = 2.4 if name == RECO else 1.2
            ax[0].plot(eq.index, eq.values, label=name, color=c, lw=lw)
            ax[1].plot(eq.index, (eq / eq.cummax() - 1).values * 100, color=c, lw=lw * 0.8)
        ax[0].set_yscale("log"); ax[0].legend(); ax[0].grid(alpha=.3)
        ax[0].set_title(f"누적 성과 (로그, 1=시작) {rep['start']} ~ {rep['end']}, 비용 {a.fee*100:.2f}%, 체결지연 {a.lag}일")
        ax[1].set_title("낙폭(%)"); ax[1].grid(alpha=.3)
        fig.tight_layout(); fig.savefig(os.path.join(out, "equity.png"), dpi=120)
    except Exception as e:  # 차트 실패는 결과에 영향 없음
        print("chart skipped:", e)

    pd.set_option("display.width", 220)
    fmt = summ.copy()
    for c in ("CAGR", "MDD", "Vol", "WorstYear", "BestYear", "Worst3yCAGR"):
        fmt[c] = (fmt[c] * 100).round(1)
    print(json.dumps(check, ensure_ascii=False))
    print(fmt.round(2).to_string())
    print(json.dumps({k: rep[k] for k in ("start", "end", "periods", "sensitivity", "grid_summary")}, ensure_ascii=False, default=lambda x: round(float(x), 4)))


if __name__ == "__main__":
    main()
