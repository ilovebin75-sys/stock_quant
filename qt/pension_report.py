#!/usr/bin/env python3
"""연금 ETF 장중 매매신호 리포트 (읽기 전용 리포트 + 메일/텔레그램 전송만. 주문과 무관).
  python -m qt.pension_report            15:10 실시간가로 신호 계산 -> 장부 갱신 -> 메일 + 텔레그램 발송
  python -m qt.pension_report --dry      화면 출력만 (장부 저장·발송 안 함)
  python -m qt.pension_report --no-send  장부는 갱신, 발송 안 함

대상: TIME 미국나스닥100액티브(426030), TIME 미국나스닥100채권혼합50액티브(0019K0)
메일/텔레그램 설정은 QQQM 리포트와 같은 파일(~/stock_quant/qt_mail.json, qt_telegram.json)을 그대로 씀.
가상 장부: ~/stock_quant/pension_state/ledger.csv (+ pending.json: 오늘 신호, 오늘 종가 체결 가정)

v2 (2026-11-19~): 평일 15:10 실행. 지표는 426030 일봉 + 오늘 15:10 현재가(장중 미완성 봉)로 계산.
  미국장은 이 시각에 닫혀 있으므로 QQQ 대신 426030 자체 가격을 씀(과거 백테스트와 같은 방식).
  나스닥100 선물(NQ=F)·환율은 참고로만 표시.

점수 규칙 (각 +1/0/-1, 합계 -6~+6) — 모두 426030 기준
 1 종가 > MA50   2 종가 > MA20   3 MACD(12,26,9) 히스토그램 방향/교차
 4 RSI14 ≤30 +1, ≥70 -1     5 볼린저(20,2) 하단 이하 +1, 상단 이상 -1
 6 종가>MA5 & 거래량(장 마감 환산) 10일평균의 1.3배↑ & 상승 +1 (반대 -1)
의견: 426030 ≥+3 매수 / ≤-3 매도, 0019K0 ≥+4 매수 / ≤-4 매도, 그 외 보유
매수 = 보유 비중 +1/3, 매도 = -1/3. 의견은 오늘 종가 체결로 가정해 다음 실행 때 장부에 반영.
"""
import argparse
import csv
import json
import math
import os
import re
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
STATE_DIR = Path("~/stock_quant/pension_state").expanduser()
LEDGER = STATE_DIR / "ledger.csv"
PENDING = STATE_DIR / "pending.json"
FEE = 0.0005
STEP = 1 / 3
TICKERS = {"426030": "TIME 미국나스닥100액티브", "0019K0": "TIME 미국나스닥100채권혼합50액티브"}
THRESH = {"426030": 3, "0019K0": 4}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36"}
SESSION_MIN = 390                      # 09:00~15:30

# KRX 휴장일 (주말 제외). 연말에 다음 해 날짜를 추가하세요. 틀려도 매매와 무관하며, 휴장일엔 발송만 건너뜁니다.
KRX_HOLIDAYS = {
    "2026-12-25", "2026-12-31",
    "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-01", "2027-05-05", "2027-05-13",
    "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16", "2027-10-04", "2027-10-11",
    "2027-12-27", "2027-12-31",
}

FIELDS = ["price_date", "signal_date", "score", "sig_426030", "sig_0019K0", "close_426030", "close_0019K0",
          "pos_426030", "pos_0019K0", "strat_426030", "hold_426030", "strat_0019K0", "hold_0019K0",
          "trades_426030", "trades_0019K0", "note"]
SEED = {"price_date": "2026-11-13", "signal_date": "2026-11-16", "score": "-1", "sig_426030": "보유",
        "sig_0019K0": "보유", "close_426030": "37275", "close_0019K0": "12045", "pos_426030": "1.0",
        "pos_0019K0": "1.0", "strat_426030": "100.00", "hold_426030": "100.00", "strat_0019K0": "100.00",
        "hold_0019K0": "100.00", "trades_426030": "0", "trades_0019K0": "0",
        "note": "시작점(11/13 종가=100) 초기비중100%"}
V2 = "v2"                              # v2 행: sig = 그 날 15:10 신호, 그 날 종가에 체결 완료


# ---------------------------------------------------------------- 데이터 수집
def _get(url, headers=None, timeout=20):
    from .mail_report import make_ssl_context
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout, context=make_ssl_context()) as r:
        return r.read()


def naver_daily(code, count=120, fetch=_get):
    """네이버 차트 일봉 -> [(YYYY-MM-DD, open, high, low, close, volume)] 오래된 순. 장중이면 마지막 봉은 오늘(미완성)."""
    raw = fetch(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0")
    text = raw.decode("euc-kr", errors="ignore")
    rows = []
    for m in re.finditer(r'data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"', text):
        d = m.group(1)
        rows.append((f"{d[:4]}-{d[4:6]}-{d[6:]}", *[float(m.group(i)) for i in range(2, 6)], int(m.group(6))))
    if len(rows) < 60:
        raise RuntimeError(f"NAVER_{code}_NO_DATA")
    return rows


def _num(v):
    return float(str(v).replace(",", ""))


def naver_now(code, fetch=_get):
    """네이버 실시간 현재가 -> (price, 누적거래량, 'YYYY-MM-DD') 또는 None."""
    try:
        d = json.loads(fetch(f"https://polling.finance.naver.com/api/realtime/domestic/stock/{code}"))["datas"][0]
        t = str(d.get("localTradedAt", ""))[:10]
        return _num(d["closePrice"]), int(_num(d.get("accumulatedTradingVolume", 0))), t
    except Exception:
        return None


def live_rows(code, today, fetch=_get):
    """일봉 + 실시간가 병합. 반환 (rows, live여부, 메모)."""
    rows = naver_daily(code, fetch=fetch)
    now = naver_now(code, fetch=fetch)
    if now and now[2] == today:
        if rows[-1][0] == today:
            o, hi, lo, v0 = rows[-1][1], max(rows[-1][2], now[0]), min(rows[-1][3], now[0]), rows[-1][5]
            rows = rows[:-1]
        else:
            o = hi = lo = now[0]
            v0 = 0
        rows = rows + [(today, o, hi, lo, now[0], max(now[1], v0))]
    live = rows[-1][0] == today
    return rows, live, ("" if live else f"{code} 오늘 장중 시세가 없음(마지막 {rows[-1][0]}) — 전일 종가 기준")


def yahoo_daily(symbol, rng="6mo", fetch=_get):
    raw = fetch(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={rng}&interval=1d")
    res = json.loads(raw)["chart"]["result"][0]
    tz = ZoneInfo(res["meta"].get("exchangeTimezoneName") or "America/New_York")
    out = []
    for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
        if c is not None:
            out.append((datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d"), float(c)))
    return out


def last_change(symbol, fetch=_get):
    """(마지막 값, 직전 대비 %) 또는 None. 참고 표시용."""
    try:
        rows = yahoo_daily(symbol, rng="10d", fetch=fetch)
        return (rows[-1][1], (rows[-1][1] / rows[-2][1] - 1) * 100) if len(rows) >= 2 else None
    except Exception:
        return None


# ---------------------------------------------------------------- 지표 (pandas 없이, pandas 기본값과 같은 정의)
def sma(xs, n):
    return sum(xs[-n:]) / n


def ema_series(xs, span):
    a, out = 2 / (span + 1), []
    for x in xs:
        out.append(x if not out else a * x + (1 - a) * out[-1])
    return out


def rsi_wilder(xs, n=14):
    ag = al = None
    a = 1 / n
    for i in range(1, len(xs)):
        d = xs[i] - xs[i - 1]
        g, l = max(d, 0), max(-d, 0)
        ag = g if ag is None else a * g + (1 - a) * ag
        al = l if al is None else a * l + (1 - a) * al
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def stdev(xs):
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def vol_scale(now_kst, live):
    """장중 누적거래량을 장 마감 기준으로 환산하는 배수. 장중이 아니면 1."""
    if not live:
        return 1.0
    mins = (now_kst.hour - 9) * 60 + now_kst.minute
    return SESSION_MIN / mins if 30 <= mins < SESSION_MIN else 1.0


def indicators(c_list, v_list, vscale=1.0):
    """426030 종가/거래량 리스트(오래된 순, 마지막이 오늘 현재가)로 점수 계산."""
    c = c_list[-1]
    ma20, ma50 = sma(c_list, 20), sma(c_list, 50)
    m = [x - y for x, y in zip(ema_series(c_list, 12), ema_series(c_list, 26))]
    s = ema_series(m, 9)
    h, hp = m[-1] - s[-1], m[-2] - s[-2]
    sd = stdev(c_list[-20:])
    lo, hi = ma20 - 2 * sd, ma20 + 2 * sd
    rsi = rsi_wilder(c_list)
    ma5 = sma(c_list, 5)
    v_today = v_list[-1] * vscale
    vr = v_today / ((sum(v_list[-10:-1]) + v_today) / 10)
    up = c_list[-1] > c_list[-2]
    sc = {}
    sc["1 추세(현재가 vs MA50)"] = ((1 if c > ma50 else -1 if c < ma50 else 0), f"{c:,.0f} vs {ma50:,.0f}")
    sc["2 단기추세(현재가 vs MA20)"] = ((1 if c > ma20 else -1 if c < ma20 else 0), f"{c:,.0f} vs {ma20:,.0f}")
    if h > 0 and hp <= 0:
        p3, t3 = 1, "골든크로스"
    elif h < 0 and hp >= 0:
        p3, t3 = -1, "데드크로스"
    elif h > 0 and h > hp:
        p3, t3 = 1, "양(+) 확대"
    elif h < 0 and h < hp:
        p3, t3 = -1, "음(-) 확대"
    else:
        p3, t3 = 0, "양(+) 축소" if h > 0 else "음(-) 축소(반등 시도)"
    sc["3 MACD 히스토그램"] = (p3, f"{h:+,.0f} (전일 {hp:+,.0f}) {t3}")
    sc["4 RSI(14)"] = ((1 if rsi <= 30 else -1 if rsi >= 70 else 0), f"{rsi:.1f}")
    sc["5 볼린저(20,2)"] = ((1 if c <= lo else -1 if c >= hi else 0), f"하단 {lo:,.0f} / 상단 {hi:,.0f}")
    p6 = 1 if (c > ma5 and vr >= 1.3 and up) else -1 if (c < ma5 and vr >= 1.3 and not up) else 0
    sc["6 수급(거래량)"] = (p6, f"현재가 {c:,.0f} vs MA5 {ma5:,.0f}, 거래량 {vr:.2f}배(마감 환산), {'상승' if up else '하락'}")
    ex = {"c": c, "ma20": ma20, "ma50": ma50, "rsi": rsi, "hist": h, "hist_prev": hp, "bb_lo": lo, "bb_hi": hi,
          "ret1": c_list[-1] / c_list[-2] - 1, "ret5": c_list[-1] / c_list[-6] - 1, "ma5": ma5, "vr": vr}
    return sc, sum(v[0] for v in sc.values()), ex


def opinion(score, code):
    t = THRESH[code]
    return "매수" if score >= t else "매도" if score <= -t else "보유"


# ---------------------------------------------------------------- 장부
def read_ledger(path=LEDGER):
    if not path.is_file():
        return [dict(SEED)]
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows or [dict(SEED)]


def write_ledger(rows, path=LEDGER):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def read_pending(path=PENDING):
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def write_pending(p, path=PENDING):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False))
    os.replace(tmp, path)


def step_row(last, day, closes, sigs, score, note):
    """last(전 거래일 행) -> day 행. 수익 반영 후 sigs 를 day 종가에 체결."""
    new = {"price_date": day, "signal_date": day, "score": str(score), "note": note}
    for k in TICKERS:
        r = closes[k] / float(last[f"close_{k}"]) - 1
        pos = float(last[f"pos_{k}"])
        strat = float(last[f"strat_{k}"]) * (1 + pos * r)
        hold = float(last[f"hold_{k}"]) * (1 + r)
        trades = int(last[f"trades_{k}"])
        sig = sigs[k]
        npos = min(1.0, pos + STEP) if sig == "매수" else max(0.0, pos - STEP) if sig == "매도" else pos
        if abs(npos - pos) > 1e-9:
            strat *= 1 - FEE * abs(npos - pos)
            trades += 1
        new.update({f"sig_{k}": sig, f"close_{k}": f"{closes[k]:.0f}", f"pos_{k}": f"{npos:.4f}",
                    f"strat_{k}": f"{strat:.2f}", f"hold_{k}": f"{hold:.2f}", f"trades_{k}": str(trades)})
    return new


def catch_up(rows, data, today, pending):
    """오늘 이전에 끝난 거래일 중 장부에 없는 날을 확정 종가로 채운다.
    그 날의 체결 신호: pending(그 날 15:10 신호) > (구버전 마지막 행이면) 그 행의 신호 > 보유."""
    by = {k: {r[0]: r[4] for r in data[k]} for k in TICKERS}
    days = sorted(d for d in by["426030"] if rows[-1]["price_date"] < d < today and d in by["0019K0"])
    for d in days:
        last = rows[-1]
        if pending.get("date") == d:
            sigs, score, note = pending["sigs"], pending.get("score", ""), V2
        elif V2 not in last.get("note", ""):
            sigs = {k: last[f"sig_{k}"] for k in TICKERS}
            score, note = last.get("score", ""), V2 + " (전환: 이전 아침 신호로 체결)"
        else:
            sigs, score, note = {k: "보유" for k in TICKERS}, "", V2 + " (그 날 신호 없음 → 보유)"
        rows.append(step_row(last, d, {k: by[k][d] for k in TICKERS}, sigs, score, note))
    return rows


def perf(rows, k, live_close=None):
    s = [float(r[f"strat_{k}"]) for r in rows]
    h = [float(r[f"hold_{k}"]) for r in rows]
    if live_close:                                         # 오늘 현재가로 잠정 평가 (체결 전 비중)
        r = live_close / float(rows[-1][f"close_{k}"]) - 1
        s.append(s[-1] * (1 + float(rows[-1][f"pos_{k}"]) * r))
        h.append(h[-1] * (1 + r))

    def mdd(xs):
        peak, worst = xs[0], 0.0
        for x in xs:
            peak = max(peak, x)
            worst = min(worst, x / peak - 1)
        return worst
    return {"strat": s[-1] - 100, "hold": h[-1] - 100, "mdd_s": mdd(s) * 100, "mdd_h": mdd(h) * 100,
            "pos": float(rows[-1][f"pos_{k}"]), "trades": int(rows[-1][f"trades_{k}"]), "n": len(rows) - 1}


# ---------------------------------------------------------------- QQQM 허용 토큰 안내 (읽기만)
ARM_WARN = [False]


def arm_text(config_path="~/stock_quant/qt_config.json"):
    """QQQM 리포트와 같은 허용 토큰 만료 안내 줄. 실패해도 리포트에는 영향 없음."""
    try:
        from .core.common import NY
        from .core.safety import arm_status, read_arm
        from .report import arm_line
        p = Path(config_path).expanduser()
        gl = json.loads(p.read_text()).get("global", {}) if p.is_file() else {}
        st = arm_status(read_arm(gl), datetime.now(NY))
        ARM_WARN[0] = "⚠" in arm_line(st)
        return arm_line(st)
    except Exception as exc:
        return f"[허용 토큰] 확인 실패({type(exc).__name__})"


# ---------------------------------------------------------------- 본문
WD = "월화수목금토일"


def render(now, sc, score, ex, data, rows, ctx, notes):
    s426, s019 = opinion(score, "426030"), opinion(score, "0019K0")
    e, b = data["426030"], data["0019K0"]
    pct = lambda a, b_: (a / b_ - 1) * 100
    L = []
    subject = f"[연금ETF 신호] {now:%m-%d}({WD[now.weekday()]}) {now:%H:%M} — 426030: {s426} · 0019K0: {s019}"
    L.append(f"기준: {now:%Y-%m-%d %H:%M} 현재가 (장 마감 15:30 전 매매용)")
    L.append("")
    L.append("1) 오늘의 결론")
    act = {"매수": "보유 비중 +1/3 분할매수", "매도": "보유 비중 -1/3 분할매도", "보유": "매매 없음, 현재 비중 유지"}
    for code, sig in (("426030", s426), ("0019K0", s019)):
        L.append(f"■ {code} {TICKERS[code]}: 【{sig}】 (점수 {score:+d}, 기준 ±{THRESH[code]}) → {act[sig]}")
        if code == "426030":
            L.append(f"   - 현재가 {ex['c']:,.0f}: 50일선 {ex['ma50']:,.0f} {'위' if ex['c'] > ex['ma50'] else '아래'}, "
                     f"20일선 {ex['ma20']:,.0f} {'위' if ex['c'] > ex['ma20'] else '아래'}")
            L.append(f"   - MACD {sc['3 MACD 히스토그램'][1]}, RSI {ex['rsi']:.1f}")
            L.append(f"   - {sc['6 수급(거래량)'][1]}")
        else:
            L.append("   - 426030 점수를 그대로 사용. 안전자산(변동성 약 절반)이라 기준을 ±4로 더 엄격하게 적용")
    if s426 == "매도" and s019 == "보유":
        L.append("   ※ 426030 매도분은 0019K0로 옮기는 리밸런싱을 우선 고려 (퇴직연금 위험자산 70% 한도)")
    if ex["ret5"] <= -0.07 or ex["ret1"] <= -0.04:
        L.append(f"   ⚠ 급락 경보: 오늘 {ex['ret1']*100:+.1f}%, 5일 {ex['ret5']*100:+.1f}% — 한 번에 대응하지 말고 분할로")
    if s426 != "보유" or s019 != "보유":
        L.append("   주문 마감: 15:20부터 종가 동시호가, 15:30 마감 (연금계좌 주문 마감 시각은 증권사 확인)")
    L.append("")
    L.append("2) 종목 현재가")
    for code, rws in (("426030", e), ("0019K0", b)):
        L.append(f"   {code}  {rws[-1][0]}  {rws[-1][4]:,.0f}원  {pct(rws[-1][4], rws[-2][4]):+.2f}%")
    L.append("")
    L.append(f"3) 점수표 (합계 {score:+d}, 426030 기준)")
    for k, (p, t) in sc.items():
        L.append(f"   {k}: {p:+d}  [{t}]")
    L.append("")
    L.append("4) 성과 비교 — 신호대로 매매 vs 단순보유 (가상 장부, 오늘 현재가로 잠정 평가)")
    for code, rws in (("426030", e), ("0019K0", b)):
        pf = perf(rows, code, rws[-1][4] if rws[-1][0] > rows[-1]["price_date"] else None)
        L.append(f"   {code}: 신호 {pf['strat']:+.2f}% / 보유 {pf['hold']:+.2f}% / 차이 {pf['strat'] - pf['hold']:+.2f}%p"
                 f" | MDD 신호 {pf['mdd_s']:.1f}% 보유 {pf['mdd_h']:.1f}% | 비중 {pf['pos']*100:.0f}% | 거래 {pf['trades']}회")
    n = perf(rows, "426030")["n"]
    L.append(f"   추적 시작 {rows[0]['price_date']} 종가, 확정 {n}거래일" + (" (20거래일 미만이라 의미 제한적)" if n < 20 else ""))
    L.append("   참고: 과거 백테스트(426030 2024.03~2026.11, 같은 지표) 신호 +96% vs 보유 +99%, MDD -26% vs -43%")
    L.append("")
    L.append("5) 시장 참고 (점수에는 미반영)")
    nq, fx = ctx.get("nq"), ctx.get("fx")
    L.append(f"   나스닥100 선물 {nq[0]:,.1f} ({nq[1]:+.2f}%)" if nq else "   나스닥100 선물: 조회 실패")
    if fx:
        L.append(f"   원/달러 {fx[0]:,.1f} ({fx[1]:+.2f}%)" + (" — 1% 이상 변동, 환노출 영향 큼" if abs(fx[1]) >= 1 else ""))
    else:
        L.append("   원/달러: 조회 실패")
    L.append("")
    L.append("6) QQQM 자동매매 허용 토큰 (연금 리포트는 주문이 없어 토큰과 무관)")
    L.append("   " + arm_text().replace("\n", "\n   "))
    L.append("")
    L.append("7) 데이터: 네이버 일봉 + 실시간 현재가, 선물·환율 Yahoo")
    for t in notes:
        L.append(f"   ⚠ {t}")
    L.append("")
    L.append("본 메일은 기계적 기술지표 규칙에 따른 참고 정보이며 투자자문이 아닙니다. 성과는 가상 장부"
             "(수수료 0.05% 가정, 현금 이자 미반영, 신호일 종가 체결 가정) 기준입니다. 매매 결정과 책임은 본인에게 있습니다.")
    if notes:
        subject += " ⚠"
    elif ARM_WARN[0]:
        subject += " ⚠ 토큰 확인"
    return subject, "\n".join(L)


# ---------------------------------------------------------------- 실행
def build(fetch=_get, ledger_path=LEDGER, pending_path=PENDING, save=True, now=None):
    now = now or datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    notes = []
    e, live_e, n1 = live_rows("426030", today, fetch=fetch)
    b, live_b, n2 = live_rows("0019K0", today, fetch=fetch)
    notes += [n for n in (n1, n2) if n]
    if not (10000 <= b[-1][4] <= 20000):
        notes.append(f"0019K0 가격 이상치 {b[-1][4]} — 장부 갱신 보류")
    ctx = {"nq": last_change("NQ=F", fetch=fetch), "fx": last_change("KRW=X", fetch=fetch)}
    sc, score, ex = indicators([r[4] for r in e], [r[5] for r in e], vol_scale(now, live_e))
    data = {"426030": e, "0019K0": b}
    rows = read_ledger(ledger_path)
    if not any("보류" in n for n in notes):
        rows = catch_up(rows, data, today, read_pending(pending_path))
        if save:
            write_ledger(rows, ledger_path)
            if live_e and live_b:
                write_pending({"date": today, "score": score, "sigs": {k: opinion(score, k) for k in TICKERS},
                               "made_at": now.isoformat(timespec="minutes")}, pending_path)
    return render(now, sc, score, ex, data, rows, ctx, notes)


def main(argv=None):
    p = argparse.ArgumentParser(description="연금 ETF 장중 신호 리포트 (메일 + 텔레그램)")
    p.add_argument("--dry", action="store_true", help="출력만, 장부 저장·발송 안 함")
    p.add_argument("--no-send", action="store_true", help="장부 갱신만, 발송 안 함")
    p.add_argument("--force", action="store_true", help="휴장일에도 실행")
    a = p.parse_args(argv)
    now = datetime.now(KST)
    if not a.force and (now.weekday() >= 5 or now.strftime("%Y-%m-%d") in KRX_HOLIDAYS):
        print("휴장일 - 발송하지 않음")
        return 0
    ok = True
    try:
        subject, body = build(save=not a.dry)
    except Exception as exc:
        print(f"리포트 생성 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        subject = f"[연금ETF 신호] 리포트 생성 실패 {now:%Y-%m-%d %H:%M} ⚠"
        body = f"리포트를 만들지 못했습니다: {type(exc).__name__}: {exc}\n장부는 바뀌지 않았습니다."
        ok = False
    if a.dry or a.no_send:
        print(subject + "\n\n" + body)
        return 0 if ok else 1
    from . import mail_report
    try:                                                   # 메일과 텔레그램은 서로 독립
        mail_report.send(mail_report.load_mail_cfg(), subject, body)
        print("메일 발송 완료")
    except Exception as exc:
        print(f"메일 발송 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        ok = False
    tg = mail_report.notify_telegram(subject + "\n\n" + body)
    if tg:
        print("텔레그램 발송 완료")
    elif tg is False:
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
