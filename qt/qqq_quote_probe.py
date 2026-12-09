"""[2026-12-09] 한국 장 시간(미국 야간)에 키움에서 QQQ 실시간 호가가 잡히는지 기록 (읽기 전용, 주문 없음).
  python3 -m qt.qqq_quote_probe log        지금 QQQ 호가 1건을 qt/intraday/qqq_probe.csv 에 추가 (cron 으로 5분마다)
  python3 -m qt.qqq_quote_probe summary    날짜별 요약: 기록 수, 호가 있는 건수, 가격이 바뀐 횟수, 첫/마지막 시각
기록은 최근 KEEP_DAYS(30)일만 남기고 자동 삭제, cron 로그(qt_qqq_probe.log)는 실패할 때만 한 줄.
판정: 한국 09:00~15:30 동안 호가가 있고 가격이 자주 바뀌면 → 그 시간대 QQQ 실시간 시세를 쓸 수 있다."""
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
OUT = Path("~/stock_quant/qt/intraday/qqq_probe.csv").expanduser()
FIELDS = ["kst", "ok", "ask", "bid", "last", "raw_time", "err"]
KEEP_DAYS = 30           # [2026-12-09] 이보다 오래된 기록은 자동 삭제 (파일이 계속 커지지 않게)


def _num(v):
    try:
        return str(v).replace(",", "").strip().lstrip("+-") or ""
    except Exception:
        return ""


def log(profile="quant_k2"):
    exe = shutil.which("kiwoomcli") or str(Path("~/.local/bin/kiwoomcli").expanduser())
    row = {"kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "ok": 0, "ask": "", "bid": "", "last": "", "raw_time": "", "err": ""}
    try:
        r = subprocess.run([exe, "overseas", "orderbooks", "list", "--exchange", "NASDAQ", "--code", "QQQ",
                            "--profile", profile, "--format", "json"], capture_output=True, text=True, timeout=40)
        d = json.loads(r.stdout)
        row["ask"], row["bid"] = _num(d.get("sel_1bid")), _num(d.get("buy_1bid"))
        row["last"] = _num(d.get("cur_prc") or d.get("last") or "")
        row["raw_time"] = next((str(d[k]) for k in ("tm", "time", "cntr_tm", "bsop_time", "tr_time") if d.get(k)), "")
        row["ok"] = int(bool(row["ask"] and row["bid"] and row["ask"] not in ("0", "0.0000")))
        if not row["ok"]:
            row["err"] = str(d.get("return_msg", ""))[:80]
    except Exception as exc:
        row["err"] = f"{type(exc).__name__}"[:80]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(OUT.open(encoding="utf-8"))) if OUT.exists() else []
    cut = (datetime.now(KST) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    keep = [r for r in rows if r.get("kst", "") >= cut] + [row]
    if len(keep) == len(rows) + 1:                       # 지울 것 없으면 한 줄만 덧붙임
        with OUT.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if not rows:
                w.writeheader()
            w.writerow(row)
    else:                                                # 오래된 줄이 있으면 남길 것만 다시 씀
        tmp = OUT.with_suffix(".tmp")
        with tmp.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(keep)
        tmp.replace(OUT)
    if not row["ok"]:                                    # cron 로그는 실패할 때만 남긴다
        print(row)


def summary():
    if not OUT.exists():
        print("기록 없음"); return
    days = {}
    for r in csv.DictReader(OUT.open(encoding="utf-8")):
        days.setdefault(r["kst"][:10], []).append(r)
    for day, rows in sorted(days.items()):
        ok = [r for r in rows if r["ok"] == "1"]
        mids = [(r["kst"][11:16], r["ask"], r["bid"]) for r in ok]
        changes = sum(1 for a, b in zip(mids, mids[1:]) if (a[1], a[2]) != (b[1], b[2]))
        print(f"{day}: 기록 {len(rows)}건 · 호가 있음 {len(ok)}건 · 가격 바뀐 횟수 {changes}"
              + (f" · 처음 {mids[0][0]} ask {mids[0][1]} / 마지막 {mids[-1][0]} ask {mids[-1][1]}" if mids else "")
              + (f" · 오류 예: {next((r['err'] for r in rows if r['err']), '')}" if len(ok) < len(rows) else ""))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "summary"
    log() if cmd == "log" else summary()
