#!/usr/bin/env python3
"""VIX 와 SSO 장기 일봉을 내려받아 qt/bt/vix_daily.csv, qt/bt/sso_long.csv 로 저장 (읽기 전용 조회, 주문/설정 없음).
사용: python qt/bt/fetch_vix_sso.py   (인터넷 필요). VIX = FRED VIXCLS(1990~), SSO = Yahoo(수정종가, 2006~) -> 실패 시 Stooq."""
import csv, io, json, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent
UA = {"User-Agent": "Mozilla/5.0"}


def get(url, timeout=40):
    """맥 시스템 인증서를 쓰는 curl 로 내려받는다 (파이썬 urllib 은 인증서 설치가 없으면 CERTIFICATE_VERIFY_FAILED). 인증서 검증은 끄지 않는다."""
    import subprocess
    r = subprocess.run(["curl", "-fsSL", "--http1.1", "--retry", "3", "--retry-delay", "2", "--max-time", str(timeout), "-A", UA["User-Agent"], url], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl 실패({r.returncode}): {r.stderr.decode('utf-8', 'replace')[:200]}")
    return r.stdout.decode("utf-8", "replace")


def vix_fred():
    txt = get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS")
    return [(r[0], r[1]) for r in csv.reader(io.StringIO(txt)) if r and r[0][:2] in ("19", "20") and r[1] not in ("", ".")]


def vix_cboe():
    txt = get("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv")
    out = []
    for r in list(csv.reader(io.StringIO(txt)))[1:]:
        if len(r) >= 5 and r[4]:
            m, d, y = r[0].split("/")
            out.append((f"{y}-{int(m):02d}-{int(d):02d}", r[4]))
    return out


def vix():
    try:
        return vix_fred()
    except Exception as e:
        print("FRED 실패:", e, "-> Cboe 로 재시도")
        return vix_cboe()


def sso_yahoo():
    p2 = int(time.time()); p1 = int(datetime(2006, 6, 21, tzinfo=timezone.utc).timestamp())
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/SSO?period1={p1}&period2={p2}&interval=1d&events=div%7Csplit"))
    r = j["chart"]["result"][0]
    ts, q = r["timestamp"], r["indicators"]["quote"][0]
    adj = r["indicators"].get("adjclose", [{}])[0].get("adjclose") or q["close"]
    rows = []
    for t, c, a in zip(ts, q["close"], adj):
        if c is None or a is None:
            continue
        rows.append((datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), f"{c:.4f}", f"{a:.4f}"))
    return rows


def sso_stooq():
    txt = get("https://stooq.com/q/d/l/?s=sso.us&i=d")
    return [(r[0], r[4], r[4]) for r in list(csv.reader(io.StringIO(txt)))[1:] if len(r) >= 5 and r[4]]


v = vix()
with open(OUT / "vix_daily.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["date", "vix_close"]); w.writerows(v)
print("VIX", len(v), v[0][0], "~", v[-1][0])
try:
    s = sso_yahoo(); src = "yahoo(adj)"
except Exception as e:
    print("Yahoo 실패:", type(e).__name__, e, "-> Stooq 로 재시도"); s = sso_stooq(); src = "stooq(close)"
with open(OUT / "sso_long.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["date", "close", "adj_close"]); w.writerows(s)
print("SSO", len(s), s[0][0], "~", s[-1][0], src)
