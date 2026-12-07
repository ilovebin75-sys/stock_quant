#!/usr/bin/env python3
"""나스닥선물(NQ=F) -> 한국지수 인버스 관찰 모듈. *** 주문 없음: 자료 저장 + 지연 측정 + 신호 알림만 ***
  python -m qt.intraday_watch collect        1분봉 저장(병합·중복제거) + NQ 지연 기록
  python -m qt.intraday_watch signal         저장 자료로 지금 신호 계산 (화면 출력만)
  python -m qt.intraday_watch watch          한국 정규장(평일 09:00~15:30 KST) 동안 1분마다 수집+신호, 신호 시 텔레그램 (하루 1회)
저장: ~/stock_quant/qt/intraday/store/<이름>.csv (ts,close,volume,high,low)  지연: delay_log.csv  신호: signal_log.csv
신호(기본): 최근 15분 NQ 하락률 <= -0.5%  AND  하락폭이 과거 15분 변동 표준편차의 3배 이상  AND  15분 거래량이 평소 중앙값의 2배 이상
"""
import argparse
import csv
import json
import subprocess
import sys
import time
from datetime import datetime, time as dtime
from pathlib import Path
from statistics import median, pstdev
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
BASE = Path("~/stock_quant/qt/intraday").expanduser()
KEEP_DAYS = 90   # 1분봉 보관 기간(일). 넘은 봉은 저장할 때 자동 삭제. 기록 CSV(signal/paper/delay)는 삭제 안 함
SYMBOLS = {"NQ": "NQ=F", "KS11": "^KS11", "INV1X": "114800.KS", "INV2X": "252670.KS", "KODEX200": "069500.KS",
           "IXIC": "^IXIC", "NDX": "^NDX", "QQQ": "QQQ"}
US_EXT = ("IXIC", "NDX", "QQQ")      # [2026-12-07] 나스닥 23시간 거래(미국 야간 21~04시 ET = 한국 11~18시) 관찰용, includePrePost=true
UA = "Mozilla/5.0"          # 긴 브라우저 UA 는 야후가 429 로 막았다(2026-12-05 확인). 단순 UA 는 정상.



def krx_open(dt):
    dt = dt.astimezone(KST)
    return dt.weekday() < 5 and dtime(9, 0) <= dt.time() <= dtime(15, 30)


def parse_yahoo(obj):
    """Yahoo chart JSON -> [(ts, close, volume, high, low)] (close 없는 봉 제외)."""
    try:
        r = obj["chart"]["result"][0]
        ts = r.get("timestamp") or []
        q = r["indicators"]["quote"][0]
    except Exception:
        return []
    out = []
    for i, t in enumerate(ts):
        c = (q.get("close") or [None] * len(ts))[i]
        if c is None:
            continue
        v = (q.get("volume") or [0] * len(ts))[i] or 0
        h = (q.get("high") or [c] * len(ts))[i]
        lo = (q.get("low") or [c] * len(ts))[i]
        out.append((int(t), float(c), int(v), float(h if h is not None else c), float(lo if lo is not None else c)))
    return out


def merge(existing, rows):
    """ts 기준 중복제거 병합(새 값 우선). 정렬된 리스트 반환."""
    d = {r[0]: tuple(r) for r in existing}
    for r in rows:
        d[r[0]] = tuple(r)
    return [d[k] for k in sorted(d)]


def load_store(name):
    p = BASE / "store" / (name + ".csv")
    if not p.is_file():
        return []
    out = []
    with p.open() as f:
        for row in csv.reader(f):
            try:
                out.append((int(row[0]), float(row[1]), int(float(row[2])), float(row[3]), float(row[4])))
            except Exception:
                continue
    return out


def prune(rows, keep_days=KEEP_DAYS, now=None):
    cut = (int(time.time()) if now is None else now) - keep_days * 86400
    return [r for r in rows if r[0] >= cut]


def save_store(name, rows):
    rows = prune(rows)
    d = BASE / "store"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (name + ".csv.tmp")
    with tmp.open("w", newline="") as f:
        csv.writer(f).writerows(rows)
    tmp.replace(d / (name + ".csv"))


def fetch(symbol, rng="1d", retries=2, prepost=False):
    """query1/query2 를 번갈아 시도. 429 면 잠시 쉬고 재시도, 끝내 안 되면 RATE_LIMITED 로 알림."""
    last = None
    for k in range(retries):
        host = "query1" if k % 2 == 0 else "query2"
        url = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1m&includePrePost=%s" % (
            host, symbol.replace("^", "%5E"), rng, "true" if prepost else "false")
        try:
            out = subprocess.run(["curl", "-4", "-sS", "-L", "--max-time", "20", "-A", UA, url],
                                 capture_output=True, text=True, timeout=30)
            body = out.stdout.strip()
            if out.returncode == 0 and body.startswith("{"):
                return json.loads(body)
            last = "RATE_LIMITED" if "Too Many" in body else (out.stderr or body)[:60]
        except Exception as exc:
            last = exc
        time.sleep(3 * (k + 1))
    raise RuntimeError("FETCH_FAILED_%s_%s" % (symbol, str(last)[:60]))


def collect(names=None, now=None, rng="1d"):
    """저장 후 {name: 최신 봉 ts}. NQ 는 지연(수신시각 - 최신 봉 시각, 초)을 delay_log.csv 에 기록."""
    res = {}
    for name in (names or SYMBOLS):
        try:
            rows = parse_yahoo(fetch(SYMBOLS[name], rng, prepost=name in US_EXT))
        except Exception as exc:
            print("수집 실패 %s: %s" % (name, exc), file=sys.stderr)
            continue
        if not rows:
            continue
        recv = int(time.time()) if now is None else now
        save_store(name, merge(load_store(name), rows))
        res[name] = rows[-1][0]
        time.sleep(1.5)
        if name == "NQ":
            log_row("delay_log.csv", [datetime.fromtimestamp(recv, KST).isoformat(timespec="seconds"),
                                       recv, rows[-1][0], recv - rows[-1][0], int(krx_open(datetime.fromtimestamp(recv, KST)))])
    return res


def log_row(fname, row):
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / fname).open("a", newline="") as f:
        csv.writer(f).writerow(row)


def evaluate(rows, n=15, min_drop=0.005, z_min=3.0, vol_min=2.0):
    """rows: NQ 1분봉. 반환 dict(triggered, drop, z, vol_ratio, ...). 자료 부족하면 triggered=False, reason."""
    if len(rows) < n * 20:
        return {"triggered": False, "reason": "DATA_SHORT(%d)" % len(rows)}
    ts = [r[0] for r in rows]
    cl = [r[1] for r in rows]
    vol = [r[2] for r in rows]
    # 겹치지 않는 n분 구간 수익률/거래량 (현재 구간 제외)
    rets, vols = [], []
    for i in range(n, len(rows) - n, n):
        if ts[i] - ts[i - n] > n * 60 * 3:      # 휴장 갭이 낀 구간은 제외
            continue
        rets.append(cl[i] / cl[i - n] - 1)
        vols.append(sum(vol[i - n + 1:i + 1]))
    if len(rets) < 20:
        return {"triggered": False, "reason": "BASELINE_SHORT(%d)" % len(rets)}
    sigma = pstdev(rets) or 1e-9
    base_v = median(vols) or 1
    if ts[-1] - ts[-1 - n] > n * 60 * 3:
        return {"triggered": False, "reason": "GAP"}
    drop = cl[-1] / cl[-1 - n] - 1
    z = -drop / sigma
    vr = sum(vol[-n:]) / base_v
    trig = drop <= -min_drop and z >= z_min and vr >= vol_min
    return {"triggered": trig, "drop": drop, "z": z, "vol_ratio": vr, "sigma": sigma,
            "last_ts": ts[-1], "last": cl[-1], "n": n}


def prev_close_and_last(rows, day):
    """rows(1분봉)에서 day(KST date) 직전 거래일 종가와 day 의 마지막 봉 가격. 없으면 (None, None)."""
    prev = last = None
    for r in rows:
        d = datetime.fromtimestamp(r[0], KST).date()
        if d < day:
            prev = r[1]
        elif d == day:
            last = r[1]
    return prev, last


def entry_filter(ks_rows, inv_rows, day):
    """코스피 전일대비 + , 인버스2배 전일대비 - 이면 True (+ 두 등락률 반환)."""
    kp, kl = prev_close_and_last(ks_rows, day)
    ip, il = prev_close_and_last(inv_rows, day)
    if not (kp and kl and ip and il):
        return False, None, None
    kc, ic = kl / kp - 1, il / ip - 1
    return (kc > 0 and ic < 0), kc, ic


def simulate_paper(inv_rows, entry_ts, entry_px, grace=300, exit_hhmm=(15, 0)):
    """가상매매: entry_ts 이후 grace(5분) 지난 뒤 종가가 평단 이하로 내려오면 손절, 아니면 마감(exit_hhmm 이전 마지막 봉)에 매도.
    반환 (사유, 청산ts, 청산가, 수익률)."""
    last = None
    for r in inv_rows:
        if r[0] <= entry_ts:
            continue
        t = datetime.fromtimestamp(r[0], KST)
        if (t.hour, t.minute) > exit_hhmm:
            break
        last = r
        if r[0] >= entry_ts + grace and r[1] <= entry_px:
            return "STOP", r[0], r[1], r[1] / entry_px - 1
    if last is None:
        return "NO_DATA", None, None, None
    return "CLOSE", last[0], last[1], last[1] / entry_px - 1


def paper_trade(day=None):
    """저장 자료로 당일 가상매매 1회 판정(신호 시점 = 마지막 신호 봉). 조건 충족 시 paper_log.csv 에 기록."""
    day = day or datetime.now(KST).date()
    ok, kc, ic = entry_filter(load_store("KS11"), load_store("INV2X"), day)
    return ok, kc, ic


def format_alert(ev, ks=None):
    t = datetime.fromtimestamp(ev["last_ts"], KST).strftime("%m-%d %H:%M")
    s = "[관찰신호] 나스닥선물 급락 감지 (주문 없음)\n시각 %s KST\nNQ %.2f  최근%d분 %+.2f%%  (평소 변동의 %.1f배, 거래량 %.1f배)" % (
        t, ev["last"], ev["n"], ev["drop"] * 100, ev["z"], ev["vol_ratio"])
    if ks:
        s += "\nKOSPI %.2f" % ks
    return s


def send_alert(text):
    try:
        from .mail_report import notify_telegram
        return notify_telegram(text)
    except Exception as exc:
        print("알림 실패: %s" % exc, file=sys.stderr)
        return False


NQ_SLOPE = -0.033     # %/분 (12/4: T0 후 25분)
KS_SLOPE = -0.061
WINDOW = 25


def at_or_before(rows, ts):
    px = None
    for r in rows:
        if r[0] <= ts:
            px = r[1]
        else:
            break
    return px


def find_t0s(inv_rows, day, low=-0.01):
    """인버스2배가 당일 09:00 대비 low(-1%) 이하였다가 0% 이상으로 복귀한 시각들."""
    t9 = int(datetime(day.year, day.month, day.day, 9, 0, tzinfo=KST).timestamp())
    base = at_or_before(inv_rows, t9 + 60)
    if not base:
        return []
    out, was_low = [], False
    for r in inv_rows:
        if r[0] < t9 or datetime.fromtimestamp(r[0], KST).date() != day:
            continue
        chg = r[1] / base - 1
        if chg <= low:
            was_low = True
        elif chg >= 0 and was_low:
            out.append(r[0])
            was_low = False
    return out


def slope_signal(t0, nq, ks, inv, window=WINDOW, nq_thr=NQ_SLOPE, ks_thr=KS_SLOPE):
    """T0+window 분 시점 판정. 나스닥·코스피 기울기(%/분)가 둘 다 기준보다 가파르게 하락이면 매수."""
    t1 = t0 + window * 60
    out = {"t0": t0, "t1": t1}
    for name, rows in (("nq", nq), ("ks", ks), ("inv", inv)):
        a, b = at_or_before(rows, t0), at_or_before(rows, t1)
        if not a or not b:
            return {"buy": False, "reason": "NO_DATA_" + name}
        out[name] = (b / a - 1) * 100 / window
    out["entry_px"] = at_or_before(inv, t1)
    out["buy"] = out["nq"] <= nq_thr and out["ks"] <= ks_thr
    return out


def watch(once_per_day=True, poll=60, now_fn=None, sleeper=time.sleep):
    now_fn = now_fn or (lambda: datetime.now(KST))
    done = set()
    while True:
        now = now_fn()
        if now.time() > dtime(15, 35):
            print("장 종료 - 종료")
            return
        if krx_open(now):
            names = ["NQ"] + (["KS11", "INV1X", "INV2X", "KODEX200", "IXIC", "NDX", "QQQ"] if now.minute % 5 == 0 else [])
            collect(names)
            nq, ks, inv = load_store("NQ"), load_store("KS11"), load_store("INV2X")
            for t0 in find_t0s(inv, now.date()):
                if t0 in done or now.timestamp() < t0 + WINDOW * 60:
                    continue
                done.add(t0)
                sg = slope_signal(t0, nq, ks, inv)
                tt = datetime.fromtimestamp(t0, KST).strftime("%H:%M")
                print(now.strftime("%H:%M"), "T0", tt, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in sg.items()})
                log_row("signal_log.csv", [now.isoformat(timespec="seconds"), tt, sg.get("nq"), sg.get("ks"), sg.get("inv"), sg.get("buy")])
                if sg.get("buy"):
                    log_row("paper_log.csv", [now.isoformat(timespec="seconds"), "ENTRY", sg["entry_px"], "", "", "T0 %s" % tt])
                    send_alert("[관찰신호] 가상매수: 인버스2배 %.0f\nT0 %s 후 %d분 기울기  나스닥 %+.3f%%/분 (기준 %+.3f), 코스피 %+.3f%%/분 (기준 %+.3f)\n주문 없음 - 5분 뒤 평단 이탈 시 손절, 종가 매도" % (
                        sg["entry_px"], tt, WINDOW, sg["nq"], NQ_SLOPE, sg["ks"], KS_SLOPE))
        sleeper(poll)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["collect", "signal", "watch"])
    p.add_argument("--range", default="1d", help="collect 기간 (처음 한 번만 7d)")
    a = p.parse_args(argv)
    if a.cmd == "collect":
        print(collect(rng=a.range))
    elif a.cmd == "signal":
        print(evaluate(load_store("NQ")))
    else:
        watch()


if __name__ == "__main__":
    main()
