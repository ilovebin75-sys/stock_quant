"""일일 리포트용 일목균형표(구름대) 현황 (읽기 전용, 주문 없음).

켜진 전략의 종목마다 키움 일봉으로 일목균형표(전환 9, 기준 26, 선행B 52, 선행 26일)를 계산해
  - 완결된 마지막 봉의 종가가 구름 위 / 구름 안 / 구름 아래 인지,
  - 최근 5거래일 안에 구름 위 -> 아래, 아래 -> 위로 바뀐 종목
을 정리한다. 계산은 strategies/ichimacd.py 의 ichimoku() 를 그대로 쓴다.

주의: 키움 원본 일봉은 액면분할이 반영되지 않는다. 하루 변동이 분할 비율(1/2, 1/3 ...)에 가깝게 급변한 날은
분할로 보고 그 이전 봉을 같은 비율로 맞춘다(이 경우 종목 옆에 '분할보정' 표시).
"""
import json
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path

from .core.common import NY
from .core.indicators import ema, macd, rsi_wilder
from .strategies.ichimacd import ichimoku

WARM = 52 + 26 - 1            # 구름이 처음 생기는 봉 (index)
LOOKBACK = 5                  # 위<->아래 전환을 찾는 최근 거래일 수
ABOVE, INSIDE, BELOW = "위", "안", "아래"


def _dec(v):
    return Decimal(str(v).replace(",", "").strip().lstrip("+-"))


def parse_bars(rows, now_ny):
    """키움 일봉 -> [(날짜, 고, 저, 종)] 오래된 순. 진행 중인 봉(미국 정규장 마감 전)은 제외. 이상한 행은 건너뜀."""
    done_today = now_ny.time() >= time(16, 5)
    today = now_ny.date()
    bars = {}
    for r in rows or []:
        try:
            d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
            c, h, lo = _dec(r["cur_prc"]), _dec(r["high_pric"]), _dec(r["low_pric"])
        except Exception:
            continue
        if c <= 0 or d > today or (d == today and not done_today):
            continue
        if not (0 < lo <= h and lo <= c <= h):
            h = lo = c                                      # 고/저가가 이상하면 종가로 대체
        bars[d] = (h, lo, c)
    out = [(d,) + bars[d] for d in sorted(bars)]
    return out


def adjust_splits(bars):
    """하루 종가 변동이 분할 비율(정수 k)에 가까우면 분할로 보고 이전 봉을 맞춘다. (보정 목록 반환)"""
    bars = [list(b) for b in bars]
    fixed = []
    for i in range(1, len(bars)):
        prev, cur = bars[i - 1][3], bars[i][3]
        ratio = cur / prev
        k = None
        if ratio <= Decimal("0.56"):
            k = round(1 / ratio)                      # 정방향 분할 k:1
            ok = k >= 2 and abs(ratio * k - 1) <= Decimal("0.12")
            f = Decimal(k)
        elif ratio >= Decimal("1.8"):
            k = round(ratio)                          # 역분할 1:k
            ok = k >= 2 and abs(ratio / k - 1) <= Decimal("0.12")
            f = Decimal(1) / k
        else:
            ok = False
        if not ok:
            continue
        for j in range(i):
            for x in (1, 2, 3):
                bars[j][x] = bars[j][x] / f
        fixed.append((bars[i][0], int(k) if ratio <= Decimal("0.56") else -int(k)))
    return [tuple(b) for b in bars], fixed


def states(bars):
    """각 봉의 구름 상태 리스트 (구름이 아직 없는 봉은 None)."""
    hs = [b[1] for b in bars]
    ls = [b[2] for b in bars]
    cs = [b[3] for b in bars]
    ich = ichimoku(hs, ls, cs)
    out = []
    for i, x in enumerate(ich):
        if i < WARM or x["cloud_top"] is None:
            out.append(None)
        elif cs[i] > x["cloud_top"]:
            out.append(ABOVE)
        elif cs[i] < x["cloud_bottom"]:
            out.append(BELOW)
        else:
            out.append(INSIDE)
    return out, ich


def analyze(rows, now_ny):
    """한 종목의 현황 dict. 봉이 모자라면 None."""
    bars, fixed = adjust_splits(parse_bars(rows, now_ny))
    if len(bars) < WARM + 2:
        return None
    st, ich = states(bars)
    i = len(bars) - 1
    if st[i] is None:
        return None
    close = bars[i][3]
    top, bot = ich[i]["cloud_top"], ich[i]["cloud_bottom"]
    gap = (close - top) / top if st[i] == ABOVE else ((close - bot) / bot if st[i] == BELOW else None)
    # 전환: 직전 LOOKBACK 개 봉 중 (구름 안 제외) 반대편에 있던 가장 최근 날
    recent = [(k, st[k]) for k in range(max(0, i - LOOKBACK), i) if st[k] is not None]
    move, ago = None, None
    if st[i] in (ABOVE, BELOW):
        opp = BELOW if st[i] == ABOVE else ABOVE
        for k, s in reversed(recent):
            if s == opp:
                move, ago = f"{opp}→{st[i]}", i - k
                break
    prev = st[i - 1]
    return {"state": st[i], "prev": prev, "gap": gap, "close": close, "top": top, "bottom": bot,
            "last_date": bars[i][0], "move": move, "ago": ago, "split_fixed": fixed,
            "closes": [b[3] for b in bars]}


def fetch_rows(io, exchange, symbol):
    p = io._cli("candles", "stock-daily", "--exchange", exchange, "--code", symbol,
                "--adjusted", "raw", "--fx-applied", "no", "--pages", "3", require_code=False, timeout=90)
    rows = p.get("result_list")
    return rows if isinstance(rows, list) else None


def _pct(x):
    return "" if x is None else f" {float(x) * 100:+.1f}%"


def render_lines(results, failed, now_ny):
    """results: {종목: analyze() 결과}. 리포트 문단(문자열)."""
    if not results:
        return "=== 일목균형표(구름대) ===\n일봉 데이터가 부족해 계산하지 못했습니다." + (f" ({', '.join(failed)})" if failed else "")
    last = max(r["last_date"] for r in results.values())
    lines = [f"=== 일목균형표(구름대) 현황 · {last.isoformat()} 종가 기준 ==="]

    def tag(sym, r):
        s = f"{sym}{_pct(r['gap'])}"
        if r["split_fixed"]:
            s += "(분할보정)"
        return s

    for st, title in ((ABOVE, "구름 위"), (INSIDE, "구름 안"), (BELOW, "구름 아래")):
        names = sorted((s for s, r in results.items() if r["state"] == st), key=lambda s: -(results[s]["gap"] or 0))
        lines.append(f"{title} ({len(names)}): " + (" · ".join(tag(s, results[s]) for s in names) if names else "없음"))
    falls = [(s, r) for s, r in results.items() if r["move"] == f"{ABOVE}→{BELOW}"]
    rises = [(s, r) for s, r in results.items() if r["move"] == f"{BELOW}→{ABOVE}"]

    def when(r):
        return "어제" if r["ago"] == 1 else f"{r['ago']}일 전"

    lines.append(f"최근 {LOOKBACK}거래일 구름 위→아래 (이탈): " + (" · ".join(f"{s}({when(r)} 구름 위)" for s, r in falls) if falls else "없음"))
    lines.append(f"최근 {LOOKBACK}거래일 구름 아래→위 (돌파): " + (" · ".join(f"{s}({when(r)} 구름 아래)" for s, r in rises) if rises else "없음"))
    chg = [(s, r) for s, r in results.items() if r["prev"] is not None and r["prev"] != r["state"]]
    if chg:
        lines.append("전일 대비 구름 상태 변화: " + " · ".join(f"{s} {r['prev']}→{r['state']}" for s, r in sorted(chg)))
    if failed:
        lines.append(f"(일봉 부족/미확인: {', '.join(failed)})")
    return "\n".join(lines)


# ---- 종합 점수 (-3 ~ +3, 참고용) -------------------------------------------------------------
LABELS = {3: "강력매수", 2: "매수", 1: "약한매수", 0: "중립", -1: "약한매도", -2: "매도", -3: "강력매도"}


def _avg(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _rint(x):
    """0.5 는 0 에서 먼 쪽으로 반올림 (파이썬 round 의 짝수 반올림을 쓰지 않음)."""
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def score_symbol(r):
    """세 축을 각각 -1~+1 로 점수화해 더한다 (합계 -3~+3, 반올림해 정수 점수).
      추세   = 평균(일목 구름 위+1/안0/아래-1, 종가>200일선, EMA20>EMA60)  (데이터 없는 항목은 제외)
      모멘텀 = 평균(MACD>시그널, 히스토그램이 3일 전보다 커짐)
      RSI    = 70 이상 -0.5(과열 주의), 30 이하 +0.5(과매도 반등 여지), 그 사이 0 (추세·모멘텀 판단을 살짝 보정만 함)
    반환: {score, label, raw, trend, momentum, rsi_part, rsi, parts(문자열 리스트)}"""
    cl = r["closes"]
    st = r["state"]
    t, notes = [], []
    t.append(1 if st == ABOVE else (-1 if st == BELOW else 0))
    notes.append(f"구름 {st}")
    if len(cl) >= 200:
        sma = sum(cl[-200:]) / 200
        t.append(1 if cl[-1] > sma else -1)
        notes.append("200일선 " + ("위" if cl[-1] > sma else "아래"))
    if len(cl) >= 60:
        up = ema(cl, 20) > ema(cl, 60)
        t.append(1 if up else -1)
        notes.append("EMA20" + (">" if up else "<") + "60")
    trend = _avg(t)
    mo = []
    m = macd(cl)
    if m is not None:
        mo.append(1 if m[0] > m[1] else -1)
        notes.append("MACD " + ("골든" if m[0] > m[1] else "데드"))
        m3 = macd(cl[:-3])
        if m3 is not None:
            mo.append(1 if (m[0] - m[1]) > (m3[0] - m3[1]) else -1)
    momentum = _avg(mo)
    rsi = rsi_wilder(cl)
    rp = 0.0
    if rsi is not None:
        v = float(rsi)
        rp = -0.5 if v >= 70 else (0.5 if v <= 30 else 0.0)
        notes.append(f"RSI {v:.0f}")
    raw = trend + momentum + rp
    sc = max(-3, min(3, _rint(raw)))
    return {"score": sc, "label": LABELS[sc], "raw": raw, "trend": trend, "momentum": momentum, "rsi_part": rp,
            "rsi": None if rsi is None else float(rsi), "parts": notes}


def render_scores(results, holdings, now_ny):
    """종목별 종합 점수 문단. holdings: {종목: {'pl_rt': 평단 대비 수익률(%)}} (없으면 생략)."""
    rows = []
    for sym, r in results.items():
        try:
            rows.append((sym, score_symbol(r)))
        except Exception:
            continue
    if not rows:
        return ""
    rows.sort(key=lambda x: (-x[1]["score"], -x[1]["raw"], x[0]))
    last = max(r["last_date"] for r in results.values())
    lines = [f"=== 종목별 종합 점수 (-3 강력매도 ~ +3 강력매수) · {last.isoformat()} 종가 기준 ==="]
    for sym, x in rows:
        h = (holdings or {}).get(sym) or {}
        pl = f" · 평단 대비 {h['pl_rt']:+.1f}%" if h.get("pl_rt") is not None else ""
        lines.append(f"{x['score']:+d}".replace("+0", " 0") + f" {x['label']}  {sym}  ({' · '.join(x['parts'])}){pl}")
    lines.append("점수 = 추세(구름·200일선·EMA20/60) + 모멘텀(MACD·히스토그램) + RSI(70↑ 과열 -0.5, 30↓ 과매도 +0.5) 합계를 반올림. "
                 "주문과 무관한 참고용이며, 전략의 매매 조건은 바뀌지 않습니다.")
    return "\n".join(lines)


def read_holdings(io):
    """키움 잔고에서 종목별 평단 대비 수익률(%) -> {종목: {'pl_rt': float}}. 실패하면 빈 dict."""
    out = {}
    try:
        for x in io._cli("accounts", "balance").get("result_list", []):
            if isinstance(x, dict) and x.get("stk_cd"):
                try:
                    out[str(x["stk_cd"]).strip().upper()] = {"pl_rt": float(str(x["pl_rt"]).replace(",", ""))}
                except Exception:
                    out[str(x["stk_cd"]).strip().upper()] = {}
    except Exception:
        pass
    return out


def section(config_path, fetch=None, now_ny=None, holdings_fn=None):
    """켜진 전략 종목의 일목균형표 현황 문단. 어떤 오류가 나도 리포트 본문에는 영향을 주지 않는다(빈 문자열 대신 안내 한 줄)."""
    try:
        cfg = json.loads(Path(config_path).expanduser().read_text())
        now = now_ny or datetime.now(NY)
        targets = {}
        for sid, sc in cfg["strategies"].items():
            if sc.get("enabled") and sc.get("symbol") and not sc.get("group"):
                targets.setdefault(str(sc["symbol"]).upper(), sc.get("exchange", "NASDAQ"))
        if not targets:
            return ""
        io = None
        if fetch is None:
            from .core.broker import KiwoomIO
            io = KiwoomIO(cfg.get("global", {}).get("profile", "quant_bin"))
            fetch = lambda ex, sym: fetch_rows(io, ex, sym)
            holdings_fn = holdings_fn or (lambda: read_holdings(io))
        results, failed = {}, []
        for sym, ex in targets.items():
            try:
                r = analyze(fetch(ex, sym), now)
            except Exception:
                r = None
            if r is None:
                failed.append(sym)
            else:
                results[sym] = r
        text = render_lines(results, failed, now)
        try:                                                      # 종합 점수는 실패해도 구름대 문단은 그대로
            sc_text = render_scores(results, holdings_fn() if holdings_fn else {}, now)
            if sc_text:
                text += "\n\n" + sc_text
        except Exception:
            pass
        return text
    except Exception as exc:
        return f"=== 일목균형표(구름대) ===\n계산하지 못했습니다 ({type(exc).__name__})"


if __name__ == "__main__":
    import sys
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "stock_quant/qt_config.json")
    print(section(cfg_path))
