"""VIX 일봉 종가 수집 (읽기 전용, 공개 CSV). Cboe 공식 CSV 를 우선, 실패하면 FRED(VIXCLS) 로 대체하고 둘 다 되면 더 최근 날짜를 쓴다.
맥 파이썬 urllib 은 인증서가 없을 수 있어 시스템 curl 로 내려받는다(인증서 검증은 끄지 않음). 받은 결과는 캐시 파일에 저장하고,
네트워크가 모두 실패하면 캐시를 그대로 돌려준다 -> 호출한 전략이 '전 거래일 종가인지' 날짜로 최신성을 검사한다(오래되면 주문 없음)."""
import csv
import io
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .common import NY, Blocked

CBOE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS"


UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def _curl(url, timeout=40):
    """시스템 curl 로 받는다. 주소별 헤더: Cboe 는 브라우저 UA + Referer 가 없으면 403, Yahoo/FRED 는 단순 UA 만 (Referer 를 붙이면 거절될 수 있음)."""
    hdr = ["-A", UA, "-H", "Accept: application/json, text/csv, */*", "-H", "Referer: https://www.cboe.com/"] if "cboe.com" in url else ["-A", "Mozilla/5.0"]
    r = subprocess.run(["curl", "-fsSL", "--http1.1", "--retry", "2", "--retry-delay", "2", "--max-time", str(timeout), *hdr, url], capture_output=True)
    if r.returncode != 0:
        raise Blocked(f"VIX_FETCH_FAILED_curl{r.returncode}")
    return r.stdout.decode("utf-8", "replace")


def parse_cboe(txt):
    """DATE(MM/DD/YYYY),OPEN,HIGH,LOW,CLOSE -> [(YYYY-MM-DD, close)]"""
    out = []
    for r in list(csv.reader(io.StringIO(txt)))[1:]:
        if len(r) >= 5 and r[4].strip():
            try:
                m, d, y = r[0].split("/")
                out.append((f"{int(y):04d}-{int(m):02d}-{int(d):02d}", float(r[4])))
            except ValueError:
                continue
    return out


def parse_fred(txt):
    out = []
    for r in csv.reader(io.StringIO(txt)):
        if len(r) >= 2 and r[0][:2] in ("19", "20") and r[1] not in ("", "."):
            try:
                out.append((r[0], float(r[1])))
            except ValueError:
                continue
    return out


def merge(*series):
    """같은 날짜는 먼저 준 쪽(우선순위 높은 소스)을 쓴다."""
    seen, out = set(), []
    for s in series:
        for d, v in s:
            if d not in seen:
                seen.add(d); out.append((d, v))
    return sorted(out)


def read_cache(path):
    p = Path(path).expanduser()
    if not p.is_file():
        return []
    with p.open() as f:
        return [(r["date"], float(r["close"])) for r in csv.DictReader(f)]


def write_cache(path, rows):
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.writer(f); w.writerow(["date", "close"]); w.writerows([(d, f"{v:.4f}") for d, v in rows])
    tmp.replace(p)


def load_vix(cache_path, fetch=_curl, fresh_date=None):
    """최근 VIX 종가 [(날짜, 종가)] 오름차순 (최대 마지막 400일). 네트워크 실패 시 캐시, 캐시도 없으면 Blocked.
    fresh_date(YYYY-MM-DD) 가 주어지고 캐시가 그 날짜 이상까지 있으면 내려받지 않는다."""
    if fresh_date:                                   # 캐시에 직전 거래일 종가가 이미 있으면 네트워크 호출을 건너뛴다 (5분마다 실행되므로)
        c = read_cache(cache_path)
        if c and c[-1][0] >= fresh_date:
            return c[-400:]
    got = []
    for url, parse in ((CBOE_URL, parse_cboe), (FRED_URL, parse_fred)):
        try:
            got.append(parse(fetch(url)))
        except Exception:
            continue
        # [2026-12-05] FRED 는 AWS 서버에서 응답이 없어 40초 x 재시도만큼 걸린다. Cboe 가 충분히 최신이면 FRED 는 부르지 않는다(보조 소스).
        if url == CBOE_URL and got and got[-1] and (not fresh_date or got[-1][-1][0] >= fresh_date):
            break
    rows = merge(*[g for g in got if g])
    if rows:
        try:
            write_cache(cache_path, rows[-400:])
        except Exception:
            pass
        return rows[-400:]
    cached = read_cache(cache_path)
    if not cached:
        raise Blocked("VIX_DATA_UNAVAILABLE")
    return cached[-400:]


# ---- 장중(지연) 시세: 폐장 30분 전 판단용 ------------------------------------------------------
CBOE_QUOTE_URL = "https://cdn-api.cboe.com/api/global/delayed_quotes/quotes/_VIX.json"      # 옛 cdn.cboe.com 주소는 cdn-api 로 307 이동, 브라우저 헤더가 없으면 403 (2026-11-28 맥 확인)
YAHOO_QUOTE_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?range=1d&interval=1m"


def parse_cboe_quote(txt):
    """Cboe 지연 시세 JSON -> {'value','time'(뉴욕 시각),'source'}. data.current_price, data.last_trade_time(뉴욕 현지시각 ISO) 사용."""
    d = json.loads(txt).get("data") or {}
    v = d.get("current_price")
    t = d.get("last_trade_time")
    if v in (None, "") or not t:
        raise Blocked("VIX_QUOTE_FIELDS_MISSING_cboe")
    ts = datetime.fromisoformat(str(t).replace("Z", "")).replace(tzinfo=NY)
    return {"value": float(v), "time": ts, "source": "cboe"}


def parse_yahoo_quote(txt):
    """Yahoo ^VIX 차트 JSON -> 마지막 1분봉 종가/시각 (epoch UTC)."""
    r = json.loads(txt)["chart"]["result"][0]
    ts, close = r.get("timestamp") or [], (r["indicators"]["quote"][0].get("close") or [])
    pairs = [(t, c) for t, c in zip(ts, close) if c is not None]
    if not pairs:
        raise Blocked("VIX_QUOTE_FIELDS_MISSING_yahoo")
    t, c = pairs[-1]
    return {"value": float(c), "time": datetime.fromtimestamp(t, timezone.utc).astimezone(NY), "source": "yahoo"}


def load_vix_now(now_ny, max_age_min=20, fetch=_curl):
    """지금 시각의 VIX. Yahoo ^VIX 1분봉 -> Cboe 지연 시세 순으로 시도해 max_age_min 분 이내인 첫 값을 돌려준다. 모두 실패/오래됨이면 Blocked
    (오래된 값이나 전일 종가로 대체하지 않는다: 그날은 주문 없음)."""
    last = "VIX_QUOTE_UNAVAILABLE"
    for url, parse in ((YAHOO_QUOTE_URL, parse_yahoo_quote), (CBOE_QUOTE_URL, parse_cboe_quote)):      # Yahoo 는 2026-11-28 맥에서 응답 확인, Cboe 는 curl 22(HTTP 오류)로 미확인
        try:
            q = parse(fetch(url))
        except Exception as exc:
            last = f"VIX_QUOTE_UNAVAILABLE_{type(exc).__name__}"
            continue
        age = (now_ny - q["time"]).total_seconds() / 60
        if q["value"] > 0 and -2 <= age <= max_age_min:
            return q
        last = f"VIX_QUOTE_STALE_{q['source']}_age{age:.0f}min"
    raise Blocked(last)
