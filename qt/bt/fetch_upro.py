#!/usr/bin/env python3
"""UPRO 일봉(종가) 을 내려받아 qt/bt/upro_long.csv 로 저장 (읽기 전용 조회, 주문/설정 없음).
사용 (~/stock_quant 에서): python3 qt/bt/fetch_upro.py   (인터넷 필요, 시스템 curl 사용). Yahoo 실패 시 Stooq."""
import csv, json, sys, time
from datetime import datetime, timezone
from pathlib import Path
import subprocess


def get(url, timeout=40):
    return subprocess.run(["curl", "-sS", "--http1.1", "-f", "-m", str(timeout), "-A", "Mozilla/5.0", url],
                          capture_output=True, text=True, check=True).stdout

OUT = Path(__file__).resolve().parent / "upro_long.csv"


def yahoo(sym="UPRO"):
    p2 = int(time.time()); p1 = int(datetime(2009, 6, 25, tzinfo=timezone.utc).timestamp())
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d&events=div%7Csplit"))
    r = j["chart"]["result"][0]
    ts, q = r["timestamp"], r["indicators"]["quote"][0]
    adj = r["indicators"].get("adjclose", [{}])[0].get("adjclose") or q["close"]
    return [(datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), f"{c:.4f}", f"{a:.4f}")
            for t, c, a in zip(ts, q["close"], adj) if c is not None and a is not None]


def stooq(sym="upro.us"):
    txt = get(f"https://stooq.com/q/d/l/?s={sym}&i=d")
    return [(r[0], r[4], r[4]) for r in list(csv.reader(txt.splitlines()))[1:] if len(r) >= 5 and r[4]]


try:
    rows, src = yahoo(), "yahoo(adj)"
except Exception as e:
    print("Yahoo 실패:", e, "-> Stooq 로 재시도")
    rows, src = stooq(), "stooq"
with OUT.open("w", newline="") as f:
    w = csv.writer(f); w.writerow(["date", "close", "adj_close"]); w.writerows(rows)
print(f"UPRO {len(rows)}행 {rows[0][0]} ~ {rows[-1][0]} 저장 ({src}) -> {OUT}")
