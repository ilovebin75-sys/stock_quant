"""지표 계산 (순수 함수, 종목 무관)."""
from datetime import datetime
from decimal import Decimal


def ema(values, n):
    """지수이동평균: alpha = 2/(n+1), 가장 오래된 값으로 시작, 시간 순서대로 누적 (pandas ewm(adjust=False) 와 동일)."""
    alpha = Decimal(2) / (n + 1)
    e = values[0]
    for v in values[1:]:
        e = alpha * v + (1 - alpha) * e
    return e


def rsi_wilder(values, n=14):
    """RSI(n). 상승/하락폭을 alpha=1/n 지수평균 (pandas ewm(alpha=1/n, adjust=False) 와 동일, qld_backtest.py 와 같은 계산).
    변화량이 n 개 미만이면 None. 하락 평균 0: 상승 평균>0 이면 100, 둘 다 0 이면 50."""
    deltas = [b - a for a, b in zip(values, values[1:])]
    if len(deltas) < n:
        return None
    gains = [d if d > 0 else Decimal(0) for d in deltas]
    losses = [-d if d < 0 else Decimal(0) for d in deltas]
    alpha = Decimal(1) / n
    ag, al = gains[0], losses[0]
    for g, l in zip(gains[1:], losses[1:]):
        ag = ag + alpha * (g - ag)
        al = al + alpha * (l - al)
    if al == 0:
        return Decimal(100) if ag > 0 else Decimal(50)
    return Decimal(100) - Decimal(100) / (1 + ag / al)


def macd(values, fast=12, slow=26, signal=9):
    """MACD 선(EMA fast - EMA slow)과 시그널 선(MACD 의 EMA signal)의 마지막 값 (macd, signal).
    EMA 는 ema() 와 같은 방식(가장 오래된 값으로 시작, alpha = 2/(n+1)). 봉이 slow+signal 개 미만이면 None."""
    if len(values) < slow + signal:
        return None
    af, as_, ag = Decimal(2) / (fast + 1), Decimal(2) / (slow + 1), Decimal(2) / (signal + 1)
    ef = es = values[0]
    sg = Decimal(0)                                    # 첫 봉의 MACD = 0
    m = Decimal(0)
    for v in values[1:]:
        ef = af * v + (1 - af) * ef
        es = as_ * v + (1 - as_) * es
        m = ef - es
        sg = ag * m + (1 - ag) * sg
    return m, sg


def compute_trend(rows, today, min_bars=90, max_stale_days=5):
    """키움 일봉(result_list: dt=YYYYMMDD, cur_prc=종가)에서 직전 종가와 EMA20/60 을 계산한다.
    - 오늘(진행 중) 봉은 제외하고 완결된 봉만 사용
    - 봉이 min_bars 개 미만이거나, 마지막 완결 봉이 max_stale_days 일보다 오래됐거나, 형식이 이상하면 None (= 매도 보류)
    """
    bars, hl, lows = {}, {}, {}
    today_open = None
    for r in rows or []:
        try:
            d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
            c = Decimal(str(r["cur_prc"]).replace(",", "").strip().lstrip("+-"))
        except Exception:
            return None
        if c <= 0:
            return None
        if d == today:                                          # [2026-12-10] 오늘(진행 중) 봉의 시가만 따로 보관 (EMA 에는 쓰지 않음). 없거나 이상하면 None
            try:
                o = Decimal(str(r["open_pric"]).replace(",", "").strip().lstrip("+-"))
                today_open = o if o > 0 else None
            except Exception:
                today_open = None
        if d >= today:
            continue
        bars[d] = c
        try:                                                    # [2026-12-02] 저가만 따로 (손절가 계산용, 고가가 없어도 저가는 보관)
            lw = Decimal(str(r["low_pric"]).replace(",", "").strip().lstrip("+-"))
            if 0 < lw <= c:
                lows[d.strftime("%Y%m%d")] = lw
        except Exception:
            pass
        try:                                                    # 고가/저가 (일목균형표 등). 없거나 이상하면 hlc 만 비운다
            h = Decimal(str(r["high_pric"]).replace(",", "").strip().lstrip("+-"))
            lo = Decimal(str(r["low_pric"]).replace(",", "").strip().lstrip("+-"))
            hl[d] = (h, lo) if 0 < lo <= h and lo <= c <= h else None
        except Exception:
            hl[d] = None
    if len(bars) < min_bars:
        return None
    days = sorted(bars)
    if (today - days[-1]).days > max_stale_days:
        return None
    closes = [bars[d] for d in days]
    mc = macd(closes)
    return {"previous_close": closes[-1], "ema20": ema(closes, 20), "ema60": ema(closes, 60),
            "rsi14": rsi_wilder(closes, 14), "sma200": (sum(closes[-200:]) / 200 if len(closes) >= 200 else None), "bars": len(closes), "last_date": days[-1].isoformat(),
            "macd": None if mc is None else mc[0], "macd_signal": None if mc is None else mc[1],   # MACD(12,26,9) 직전 종가 기준
            "today_open": today_open,                           # 오늘 시가(오늘 봉이 일봉 조회에 있을 때만, 없으면 None) - 부분 매도 P1~P3 용
            "lows": lows,                                       # {YYYYMMDD: 저가} 완결 봉 (저가가 정상인 봉만)
            "closes": [(d.strftime("%Y%m%d"), bars[d]) for d in days],   # 완결 봉 전체(오래된 순). MACD 처럼 시계열이 필요한 전략용
            # (날짜, 고가, 저가, 종가) 완결 봉 전체. 한 봉이라도 고가/저가가 없으면 None (일목균형표 전략은 주문 보류)
            "hlc": ([(d.strftime("%Y%m%d"), hl[d][0], hl[d][1], bars[d]) for d in days]
                    if all(hl.get(d) for d in days) else None)}


def _split_adjust(closes):
    """키움 일봉은 분할/병합이 반영되지 않는다. 하루 변동이 레버리지 ETF 로는 불가능한 크기(전일 대비 x1.8 초과 / x0.55 미만)이면
    정수 비율의 분할(병합)로 보고 그 이전 종가를 환산한다 (예: 3x ETF 의 2:1 분할, 1:4 병합)."""
    out = list(closes)
    for i in range(len(out) - 1, 0, -1):
        r = out[i] / out[i - 1]
        if r > Decimal("1.8"):
            k = max(2, int(r.quantize(Decimal(1))))
            out[:i] = [v * k for v in out[:i]]                 # 병합: 이전 가격을 k 배
        elif r < Decimal("0.55"):
            k = max(2, int((1 / r).quantize(Decimal(1))))
            out[:i] = [v / k for v in out[:i]]                 # 분할: 이전 가격을 1/k
    return out


def compute_ema_signal(rows, today, price, fast=10, slow=20, min_bars=None, max_stale_days=5, bull_since=None):
    """신호 종목(TQQQ) 일봉 완결 봉 + 현재가(오늘 종가로 가정)로 EMA(fast)/EMA(slow) 를 계산한다.
    오늘 봉이 rows 에 있어도 버리고 현재가로 대체한다. 데이터 부족/오래됨/이상 -> None (= 주문 보류)."""
    if price is None or price <= 0:
        return None
    bars = {}
    for r in rows or []:
        try:
            d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
            c = Decimal(str(r["cur_prc"]).replace(",", "").strip().lstrip("+-"))
        except Exception:
            return None
        if c <= 0:
            return None
        if d < today:
            bars[d] = c
    if len(bars) < (min_bars or max(30, slow * 3)):
        return None
    days = sorted(bars)
    if (today - days[-1]).days > max_stale_days:
        return None
    closes = _split_adjust([bars[d] for d in days] + [price])
    out = {"ema_fast": ema(closes, fast), "ema_slow": ema(closes, slow), "signal_price": price,
           "last_date": days[-1].isoformat(), "bars": len(closes)}
    if bull_since is not None:                                  # 롱 우선 시작용: bull_since(날짜) 이후(오늘 포함)에 EMA 강세가 한 번이라도 있었는지
        dates = days + [today]
        af, as_ = Decimal(2) / (fast + 1), Decimal(2) / (slow + 1)
        ef = es = closes[0]
        seen, first = False, None
        for i, c in enumerate(closes):
            if i:
                ef, es = af * c + (1 - af) * ef, as_ * c + (1 - as_) * es
            if dates[i] >= bull_since and ef > es and not seen:
                seen, first = True, dates[i]
        out["bull_seen_since"] = seen
        out["first_bull_date"] = None if first is None else first.isoformat()
    return out
