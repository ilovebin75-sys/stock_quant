"""KR 인버스(QQQ 15분 급락) 모의 테스트 — 주문 없음, 조회 전용.

장 마감 뒤(평일 15:45 KST, 서버 cron) 그날의 분봉으로 규칙을 그대로 돌려 모의 매매 결과를 저널에 남긴다.
신호 판단에는 그 시각까지의 분봉만 쓰므로(미래 값 안 씀) 장중에 실시간으로 했을 때와 같은 결과가 나온다.

  규칙(값은 qt/kr_inverse_qqq_bt.json 의 params):
    - KODEX 200(069500)이 전일 종가보다 높게 출발한 날만
    - 09:00~14:30 KST 에 QQQ 1분봉 직전 15분 변화율(r15)이 처음 기준(−0.40%) 이하가 된 분 → 다음 분 종가로 인버스2X(252670) 매수
    - +5%(호가 올림)에 50% 매도, +10%(호가 올림)에 나머지 매도, −2%(호가 내림) 이하면 남은 수량 전량, 남으면 일봉 종가
    - 같은 1분봉에서 손절과 목표가 둘 다 닿으면 손절 먼저 (보수적). 수수료 매수·매도 각 0.015%

키움 조회: 국내 분봉/일봉(ka10080, ka10081), QQQ 분봉(kiwoomcli overseas candles stock-minute). 주문·잔고 조회 없음.
쓰는 파일: ~/stock_quant/kr_inverse_paper/paper.jsonl (이 모의 테스트 전용, 날짜별 한 줄)

실행 (~/stock_quant 에서):
  PY=~/.local/share/uv/tools/kwcli/bin/python
  $PY -m qt.krinv.paper                     # 오늘
  $PY -m qt.krinv.paper --date 2026-12-10   # 지난 날 다시 계산 (최근 약 30일까지)
  $PY -m qt.krinv.paper --dry               # 저널에 쓰지 않고 출력만
"""
import argparse
import json
import math
import subprocess
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
CFG_FILE = Path(__file__).resolve().parent.parent / "kr_inverse_qqq_bt.json"
OUT_DIR = Path.home() / "stock_quant" / "kr_inverse_paper"
JOURNAL = OUT_DIR / "paper.jsonl"


def params():
    return json.loads(CFG_FILE.read_text(encoding="utf-8"))["params"]


# ----------------------------------------------------------------------------- 계산 (순수 함수, 테스트 대상)
def r15_series(qqq):
    """qqq: {datetime(KST, 분 단위): close}. r15(t) = close(t)/close(t−15분) − 1 (%) — t−15분 봉이 없으면 t−16·t−17분."""
    out = {}
    for t, c in qqq.items():
        for lag in (15, 16, 17):
            ref = qqq.get(t - timedelta(minutes=lag))
            if ref:
                out[t] = (c / ref - 1) * 100
                break
    return out


def find_signal(r15, day, p):
    """그날 창 안에서 r15 <= 기준 이 처음 나온 시각과 값. 없으면 (None, None)."""
    h1, m1 = map(int, p["window_start_kst"].split(":"))
    h2, m2 = map(int, p["window_end_kst"].split(":"))
    lo = datetime(day.year, day.month, day.day, h1, m1, tzinfo=KST)
    hi = datetime(day.year, day.month, day.day, h2, m2, tzinfo=KST)
    for t in sorted(r15):
        if lo <= t <= hi and r15[t] <= p["r15_threshold_pct"]:
            return t, r15[t]
    return None, None


def simulate(bars, signal_t, day_close, p):
    """bars: 시각순 [(datetime, open, high, low, close)] 인버스 1분봉. 신호 다음 분 종가 진입.
    돌려주는 값: dict(entry_kst, entry_px, legs=[(비중, 가격, 사유, 시각)], ret_pct)"""
    after = [b for b in bars if b[0] > signal_t]
    if not after:
        return None
    et, entry = after[0][0], after[0][4]
    t1, t2 = math.ceil(round(entry * (1 + p["take1_pct"] / 100), 6)), math.ceil(round(entry * (1 + p["take2_pct"] / 100), 6))
    stop = math.floor(round(entry * (1 + p["stop_pct"] / 100), 6))   # round: 100*1.1=110.00000000000001 같은 오차 방지
    pos, legs = 1.0, []
    for t, o, h, lo, c in after[1:]:
        if pos <= 1e-9:
            break
        hm = t.strftime("%H:%M")
        if lo <= stop:
            legs.append((pos, stop, "손절", hm)); pos = 0; break
        if pos >= 1 - 1e-9 and h >= t1:
            legs.append((p["take1_ratio"], t1, "익절1", hm)); pos = 1 - p["take1_ratio"]
        if h >= t2:
            legs.append((pos, t2, "익절2", hm)); pos = 0
    if pos > 1e-9:
        legs.append((pos, day_close, "종가", "15:30"))
    fee = p["fee_pct_each_side"] * 2
    ret = sum(w * (px / entry - 1) for w, px, _, _ in legs) * 100 - fee
    return {"entry_kst": et.strftime("%H:%M"), "entry_px": entry, "take1_px": t1, "take2_px": t2, "stop_px": stop,
            "legs": [{"w": round(w, 3), "px": px, "why": why, "at": at} for w, px, why, at in legs], "ret_pct": round(ret, 2)}


def evaluate(day, k200_prev_close, k200_open, qqq, inv_bars, inv_close, p):
    """하루 모의 매매 결과 한 줄."""
    rec = {"date": day.isoformat(), "k200_open_pct": round((k200_open / k200_prev_close - 1) * 100, 2)}
    r15 = r15_series(qqq)
    lo = datetime(day.year, day.month, day.day, 9, 0, tzinfo=KST)
    hi = datetime(day.year, day.month, day.day, 15, 20, tzinfo=KST)
    win = {t: v for t, v in r15.items() if lo <= t <= hi}
    rec["qqq_bars_kst_session"] = sum(1 for t in qqq if lo <= t <= hi)
    if win:
        tmin = min(win, key=win.get)
        rec["qqq_min_r15"], rec["qqq_min_r15_at"] = round(win[tmin], 3), tmin.strftime("%H:%M")
    if p.get("require_plus_open") and rec["k200_open_pct"] <= 0:
        rec.update(signal=False, note="KODEX200 플러스 출발 아님 → 매매 안 함")
        return rec
    st, sv = find_signal(r15, day, p)
    if st is None:
        rec.update(signal=False, note=f"QQQ 직전 15분이 {p['r15_threshold_pct']}% 이하로 안 내려감 → 매매 안 함")
        return rec
    sim = simulate(inv_bars, st, inv_close, p)
    rec.update(signal=True, signal_kst=st.strftime("%H:%M"), r15=round(sv, 3))
    if not sim:
        rec["note"] = "신호 뒤 인버스 분봉 없음"
        return rec
    rec.update(sim)
    return rec


# ----------------------------------------------------------------------------- 키움 조회 (읽기 전용)
def _num(x):
    s = str(x).replace("+", "").replace(",", "").strip()
    return abs(float(s)) if s not in ("", "None") else None


def _kr_pages(client, api_id, body, key, tkey, stop_before, max_pages=8):
    rows, cont, nkey = [], None, None
    for _ in range(max_pages):
        for attempt in range(5):
            try:
                r = client.fetch_page(api_id=api_id, path="/api/dostk/chart", method="POST", body=body, cont_yn=cont, next_key=nkey)
                break
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(1.5 + attempt * 1.5)
        part = r.body.get(key) or []
        rows += part
        c = r.continuation
        cont, nkey = (getattr(c, "cont_yn", None), getattr(c, "next_key", None)) if c is not None else (None, None)
        if not part or str(part[-1][tkey])[:8] < stop_before or cont != "Y" or not nkey:
            break
        time.sleep(0.6)
    return rows


def fetch_day(day, p):
    from kiwoom.core.runtime import get_client
    client = get_client(profile=p["data_profile"])
    ymd = day.strftime("%Y%m%d")
    dly = _kr_pages(client, "ka10081", {"stk_cd": p["index_code"], "base_dt": ymd, "upd_stkpc_tp": "1"},
                    "stk_dt_pole_chart_qry", "dt", ymd, max_pages=1)
    dly = sorted(dly, key=lambda r: r["dt"])
    i = next((k for k, r in enumerate(dly) if r["dt"] == ymd), None)
    if i is None or i == 0:
        raise RuntimeError(f"{day} KODEX200 일봉 없음 (휴장일?)")
    k_open, k_prev = _num(dly[i]["open_pric"]), _num(dly[i - 1]["cur_prc"])
    time.sleep(0.6)
    idl = _kr_pages(client, "ka10081", {"stk_cd": p["inverse_code"], "base_dt": ymd, "upd_stkpc_tp": "1"},
                    "stk_dt_pole_chart_qry", "dt", ymd, max_pages=1)
    inv_close = next((_num(r["cur_prc"]) for r in idl if r["dt"] == ymd), None)
    time.sleep(0.6)
    mins = _kr_pages(client, "ka10080", {"stk_cd": p["inverse_code"], "tic_scope": "1", "upd_stkpc_tp": "1"},
                     "stk_min_pole_chart_qry", "cntr_tm", ymd, max_pages=12)
    bars = []
    for r in mins:
        if str(r["cntr_tm"])[:8] != ymd:
            continue
        t = datetime.strptime(r["cntr_tm"], "%Y%m%d%H%M%S").replace(tzinfo=KST)
        bars.append((t, _num(r["open_pric"]), _num(r["high_pric"]), _num(r["low_pric"]), _num(r["cur_prc"])))
    bars.sort()
    if inv_close is None and bars:
        inv_close = bars[-1][4]
    qqq = fetch_qqq(day, p)
    return k_prev, k_open, qqq, bars, inv_close


def fetch_qqq(day, p):
    """QQQ 1분봉 {KST 시각: 종가}. 키움 cntr_tm 은 미국 동부시간. 그날 08:30 KST 이전까지 거슬러 받는다."""
    exe = shutil.which("kiwoomcli")
    if not exe:
        raise RuntimeError("kiwoomcli 없음")
    need = datetime(day.year, day.month, day.day, 8, 30, tzinfo=KST)
    for pages in (6, 15, 40):
        cmd = [exe, "overseas", "candles", "stock-minute", "--exchange", p["signal_exchange"], "--code", p["signal_symbol"],
               "--interval", "1", "--pages", str(pages), "--profile", p["data_profile"], "--format", "json"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"QQQ 분봉 조회 실패 rc={r.returncode} {' '.join((r.stderr or r.stdout or '').split())[:200]}")
        rows = json.loads(r.stdout).get("result_list") or []
        out = {}
        for x in rows:
            t = datetime.strptime(x["cntr_tm"], "%Y%m%d%H%M%S").replace(tzinfo=NY).astimezone(KST)
            out[t] = float(x["cur_prc"])
        if out and min(out) <= need:
            return out
    return out


# ----------------------------------------------------------------------------- 저널
def write(rec):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    if JOURNAL.exists():
        rows = [json.loads(l) for l in JOURNAL.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if r.get("date") != rec["date"]] + [rec]
    rows.sort(key=lambda r: r["date"])
    tmp = JOURNAL.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(JOURNAL)


def quiet_window():
    """키움 주문 시간대(뉴욕 09:20~09:55, 15:20~16:05)에는 조회하지 않는다 (대시보드 규칙과 같음)."""
    n = datetime.now(NY)
    m = n.hour * 60 + n.minute
    return 9 * 60 + 20 <= m < 9 * 60 + 55 or 15 * 60 + 20 <= m < 16 * 60 + 5


def main(argv=None):
    ap = argparse.ArgumentParser(description="KR 인버스(QQQ 15분) 모의 테스트 — 주문 없음")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘 KST)")
    ap.add_argument("--dry", action="store_true", help="저널에 쓰지 않고 출력만")
    ap.add_argument("--backfill", action="store_true", help="모의 시작 전 날짜를 사후 계산했다고 표시")
    a = ap.parse_args(argv)
    if quiet_window():
        print("키움 주문 시간대라 조회하지 않음"); return 0
    day = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else datetime.now(KST).date()
    p = params()
    try:
        k_prev, k_open, qqq, bars, inv_close = fetch_day(day, p)
    except Exception as exc:
        print(f"[{day}] 건너뜀: {type(exc).__name__} {exc}")
        return 0 if "휴장" in str(exc) else 1
    rec = evaluate(day, k_prev, k_open, qqq, bars, inv_close, p)
    rec["generated_kst"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    if a.backfill:
        rec["backfill"] = True
    print(json.dumps(rec, ensure_ascii=False))
    if not a.dry:
        write(rec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
