#!/usr/bin/env python3
"""전략 대시보드 웹 페이지 (읽기 전용). 주문을 내지 않고, 설정·장부·저널·상태 파일을 쓰지 않는다 (모두 읽기만).
전략 켜기/끄기 기능은 없다 — 서버의 set_enabled.py 등 기존 도구로 한다.

실행 (~/stock_quant 에서):
  PY=~/.local/share/uv/tools/kwcli/bin/python
  $PY -m qt.dashboard                 # http://127.0.0.1:8765 를 브라우저로 열기
  $PY -m qt.dashboard --port 9000     # 포트 변경
  $PY -m qt.dashboard --no-broker     # 키움 조회 없이 (설정 + 장부 + 저장된 일봉 파일만)
서버(AWS)에서 띄우고 맥에서 보기:
  서버: bash ~/stock_quant/qt/dashboard_start.sh          (백그라운드 실행, 이미 떠 있으면 그대로)
  맥:   ssh -N -L 8765:127.0.0.1:8765 quant  → 브라우저 http://127.0.0.1:8765
  --host 0.0.0.0 은 쓰지 말 것 (서버는 공인 IP).

보여 주는 것
  - bin계좌(qt_config.json) / k2계좌(qt_config_k2.json) 의 모든 전략, 켜짐/꺼짐, 매도 허용 여부
  - 롱숏(_pro) 전략: 신호 종목 EMA 빠른선/느린선, 지금 롱을 사는지 숏을 사는지, 신호가 바뀌는 종가(전환가),
    롱 우선 시작·정지(예산 초과)·롱 먼저 대기 상태, 양쪽 보유
  - 각 전략: 규칙(전략 파일 설명), 파라미터, 장부 보유/평단, 키움 보유/평가손익, 최근 주문, 건너뛴 주문, 추세 지표
  - NQ30(별도 프로그램) 상태
  - KR 인버스(QQQ 15분 급락) 전략 규칙과 백테스트 결과 (qt/kr_inverse_qqq_bt.json, 실매매 전)
키움 조회는 읽기 전용 명령(잔고, 현금, 일봉, 호가)만 쓰며 5분간 캐시한다.
"""
import argparse
import json
import os
import sqlite3
import threading
import time
import traceback
from datetime import date, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .core.common import NY
from .core.indicators import _split_adjust, compute_trend
from .strategies import load_strategy

HOME = Path.home()
ROOT = HOME / "stock_quant"
ACCOUNTS = [("bin", "bin전략", ROOT / "qt_config.json"), ("k2", "k2전략", ROOT / "qt_config_k2.json")]   # 화면 이름 (메일 리포트의 account_label 과 별개)
NQ30_DIR = HOME / "nq30_quant"
KRINV_FILE = Path(__file__).with_name("kr_inverse_qqq_bt.json")   # KR 인버스(QQQ 15분) 전략: 백테스트 결과만 (주문 코드 없음)
SENT = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")
CACHE_SEC = 300
STATE_TXT = {"LONG": "롱 매수", "SHORT": "숏 매수", "WAIT": "숏 대기(롱 먼저)", "PAUSED": "정지·홀딩", "NODATA": "신호 없음"}
CANDLE_CACHE_SEC = 1800          # 일봉은 장중에 바뀌지 않으므로 30분 (장중 신호는 호가로 보완)
STATE_KO = {"RESERVED": "예약", "ACKED": "접수", "PARTIAL": "부분체결", "FILLED": "체결", "CANCELLED": "취소",
            "UNKNOWN": "접수불명", "REJECTED": "거절", "EXPIRED": "만료", "NOT_SENT": "미전송"}


def f(x, nd=2):
    """Decimal/숫자 -> float (JSON 용). 실패는 None."""
    try:
        return None if x is None or x == "" else round(float(Decimal(str(x).replace(",", "").strip().lstrip("+"))), nd)
    except Exception:
        return None


def ny_now():
    return datetime.now(NY)


def quiet_window(now=None):
    """자동매매가 주문을 내는 시간대(뉴욕 평일 09:20~09:55, 15:20~16:05)에는 대시보드가 키움을 새로 조회하지 않는다.
    실행기와 같은 앱키로 동시에 조회하다 호출 제한에 걸려 주문 실행이 막히는 일을 피하려는 것 (이미 받아 둔 값은 계속 보여 줌)."""
    n = now or ny_now()
    if n.weekday() >= 5:
        return False
    m = n.hour * 60 + n.minute
    return 9 * 60 + 20 <= m < 9 * 60 + 55 or 15 * 60 + 20 <= m < 16 * 60 + 5


def market_open(now=None):
    """정규장 여부 (주말·시각만 확인, 공휴일/조기폐장은 키움 호가 날짜로 보완)."""
    n = now or ny_now()
    if n.weekday() >= 5:
        return False
    m = n.hour * 60 + n.minute
    return 9 * 60 + 30 <= m < 16 * 60


# ----------------------------------------------------------------------------- 키움 (읽기 전용)
class Broker:
    """kiwoomcli 읽기 전용 조회. 실패하면 None 을 돌려주고 사유를 errors 에 남긴다."""

    def __init__(self, profile, enabled=True):
        self.profile, self.io, self.errors = profile, None, []
        self._cache, self._lock = {}, threading.Lock()
        self.candle_fallback, self.candle_missing = set(), set()
        if not enabled:
            self.errors.append("키움 조회 꺼짐 (--no-broker)")
            return
        try:
            from .core.broker import KiwoomIO
            self.io = KiwoomIO(profile)
        except Exception as exc:
            self.errors.append(f"키움 연결 실패: {type(exc).__name__} {exc}")

    def _get(self, key, fn, ttl=CACHE_SEC, outside_quiet=False, quiet_errors=False):
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        if quiet_window() and not outside_quiet:                                              # 주문 시간대: 새 조회 없이 받아 둔 값(오래됐어도)만
            note = "자동매매 주문 시간대라 키움 새 조회를 쉬는 중 (이전 값 표시)"
            if note not in self.errors:
                self.errors.append(note)
            return hit[1] if hit else None
        self.errors = [e for e in self.errors if "주문 시간대" not in e]
        try:
            val = fn()
        except Exception as exc:
            val = None
            msg = f"{key}: {type(exc).__name__} {exc}"
            print(f"[조회 실패] {datetime.now():%m-%d %H:%M} {self.profile} {msg}", flush=True)
            if not quiet_errors and msg not in self.errors:          # 일봉 실패는 화면에 한 줄 요약으로만 (아래 candle_summary)
                self.errors.append(msg)
        with self._lock:
            self._cache[key] = (time.time(), val)
        return val

    def quotes(self, syms):
        """여러 종목 현재가 {종목: {...}} — 야후를 병렬로 (키움 앱키를 쓰지 않음), 1분(장중)/10분 캐시."""
        from concurrent.futures import ThreadPoolExecutor
        ttl = 60 if market_open() else 600
        out, todo = {}, []
        with self._lock:
            for sym in set(syms):
                hit = self._cache.get(f"yq:{sym}")
                if hit and time.time() - hit[0] < ttl:
                    if hit[1]:
                        out[sym] = hit[1]
                else:
                    todo.append(sym)
        def one(sym):
            try:
                return sym, yahoo_quote(sym)
            except Exception:
                return sym, None
        if todo:
            with ThreadPoolExecutor(max_workers=8) as ex:
                for sym, q in ex.map(one, todo):
                    with self._lock:
                        self._cache[f"yq:{sym}"] = (time.time(), q)
                    if q:
                        out[sym] = q
        return out

    def candle_summary(self):
        """일봉 조회 상황 한 줄 요약 (없으면 None)."""
        out = []
        if self.candle_fallback:
            out.append(f"키움 일봉을 못 받아 야후 자료로 대신 표시: {', '.join(sorted(self.candle_fallback))}")
        if self.candle_missing:
            out.append(f"일봉 자료 없음(키움·야후 모두 실패): {', '.join(sorted(self.candle_missing))}")
        return out

    def clear(self):
        if quiet_window():
            return
        self.candle_fallback, self.candle_missing = set(), set()                                                      # 주문 시간대에는 새로고침해도 키움을 다시 부르지 않는다
        with self._lock:
            self._cache = {k: v for k, v in self._cache.items() if k.startswith("candles:")}   # 일봉은 30분 캐시 유지
        self.errors = [e for e in self.errors if "꺼짐" in e or "연결 실패" in e]

    def balance(self):
        if not self.io:
            return None
        def run():
            out = {}
            self._throttle()
            for r in self.io._cli("accounts", "balance").get("result_list", []):
                if isinstance(r, dict) and str(r.get("stk_cd", "")).strip():
                    out[str(r["stk_cd"]).strip().upper()] = r
            return out
        return self._get("balance", run)

    def cash(self):
        if not self.io:
            return None
        def run():
            self._throttle()
            usd = [x for x in self.io._cli("accounts", "cash").get("result_list", [])
                   if isinstance(x, dict) and x.get("crnc_code") == "USD"]
            return f(usd[0].get("fc_ord_alowa")) if len(usd) == 1 else None
        return self._get("cash", run)

    def _kiwoom_candles(self, sym, ex, pages):
        """키움 일봉 (읽기 전용). 실패하면 키움이 돌려준 메시지 앞부분을 붙여 예외."""
        import subprocess
        self._throttle()
        cmd = [self.io.exe, "overseas", "candles", "stock-daily", "--exchange", ex, "--code", sym, "--adjusted", "raw",
               "--fx-applied", "no", "--pages", str(pages), "--profile", self.profile, "--format", "json"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            detail = " ".join((r.stderr or r.stdout or "").split())[:160]
            raise RuntimeError(f"KIWOOM_CANDLES_FAILED rc={r.returncode} {detail}")
        return json.loads(r.stdout)

    def _throttle(self, gap=0.5):
        """대시보드의 키움 호출 사이에 최소 간격을 둔다 (호출 제한에 걸려 실행기 조회가 막히지 않게)."""
        with self._lock:
            wait = getattr(self, "_last_call", 0) + gap - time.time()
            self._last_call = max(time.time(), getattr(self, "_last_call", 0) + gap)
        if wait > 0:
            time.sleep(wait)

    def candles(self, sym, ex, pages=3, prefer_yahoo=False):
        """일봉 result_list. 야후 -> 키움(야후가 안 될 때만) -> qt/<종목>_daily.json (저장 파일, 오래됐을 수 있음).
        [12-08] 키움 조회 한도(초당 5건, 넘으면 429·연결 끊김 104)를 실행기와 같이 쓰므로 대시보드는 야후를 먼저 쓴다."""
        def kiwoom():
            if not self.io:
                return None
            p = self._get(f"candles:{ex}:{sym}:{pages}", lambda: self._kiwoom_candles(sym, ex, pages), ttl=CANDLE_CACHE_SEC,
                          quiet_errors=True)
            r = (p or {}).get("result_list")
            return r if isinstance(r, list) and r else None
        def yahoo():
            return self._get(f"yahoo:{sym}", lambda: yahoo_daily(sym), ttl=CANDLE_CACHE_SEC, outside_quiet=True,
                             quiet_errors=True)
        order = [(yahoo, "야후"), (kiwoom, "키움 (야후 대신)")]
        for fn, name in order:
            rows = fn()
            if rows:
                if name.startswith("야후") and self.io and not prefer_yahoo:
                    self.candle_fallback.add(sym)
                return rows, name
        self.candle_missing.add(sym)
        fp = ROOT / "qt" / f"{sym.lower()}_daily.json"
        try:
            rows = json.loads(fp.read_text()).get("result_list")
            if rows:
                return rows, f"저장 파일({fp.name}, {datetime.fromtimestamp(fp.stat().st_mtime):%m-%d})"
        except Exception:
            pass
        return None, "없음"

    def quote_mid(self, sym, ex):
        """장중 현재가 — 야후 (장이 닫혀 있으면 None). [12-08] 키움 호가 조회는 실행기와 호출 한도를 나눠 쓰므로 쓰지 않는다."""
        if not market_open():
            return None
        q = self.quotes([sym]).get(sym) or {}
        try:
            return float(q["p"]) if q.get("p") else None
        except Exception:
            return None

    def _quote_mid_kiwoom(self, sym, ex):                               # 예전 방식 (쓰지 않음)
        def run():
            self._throttle()
            q = self.io._cli("orderbooks", "list", "--exchange", ex, "--code", sym)
            if q.get("stk_cd") != sym or str(q.get("dt", "")) != ny_now().strftime("%Y%m%d"):
                return None
            a, b = f(q.get("sel_1bid"), 4), f(q.get("buy_1bid"), 4)
            return (a + b) / 2 if a and b and a >= b > 0 else None
        return self._get(f"quote:{ex}:{sym}", run, ttl=60)


_yahoo_down_until = 0.0


def yahoo_daily(sym, rng="2y"):
    """키움 일봉을 못 받을 때 쓰는 야후 일봉 (키움 일봉과 같은 형식으로 바꿔 돌려준다: dt, cur_prc, high_pric, low_pric).
    키움 앱키를 쓰지 않으므로 주문 시간대에도 조회해도 된다. 종가는 분할만 반영된 값(배당 미반영)이라 키움 원본 종가와 거의 같다."""
    import subprocess
    global _yahoo_down_until
    if time.time() < _yahoo_down_until:                                 # 방금 실패했으면 30분간 다시 시도하지 않음 (화면이 느려지지 않게)
        return None
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval=1d"
    r = subprocess.run(["curl", "-fsSL", "--http1.1", "--max-time", "8", "-A", "Mozilla/5.0", url], capture_output=True)
    if r.returncode != 0:
        _yahoo_down_until = time.time() + 1800
        raise RuntimeError(f"YAHOO_FETCH_FAILED_curl{r.returncode} (30분간 야후 조회 쉼)")
    return parse_yahoo_daily(r.stdout.decode("utf-8", "replace"))


def yahoo_quote(sym):
    """야후 현재가 (정규장 기준). {p, prev, chg_pct, time} — 장이 닫혀 있으면 마지막 종가."""
    import subprocess
    if time.time() < _yahoo_down_until:
        return None
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d"
    r = subprocess.run(["curl", "-fsSL", "--http1.1", "--max-time", "6", "-A", "Mozilla/5.0", url], capture_output=True)
    if r.returncode != 0:
        return None
    m = json.loads(r.stdout.decode("utf-8", "replace"))["chart"]["result"][0]["meta"]
    p, prev = m.get("regularMarketPrice"), m.get("previousClose") or m.get("chartPreviousClose")
    if not p:
        return None
    t = m.get("regularMarketTime")
    return {"p": round(float(p), 2), "prev": round(float(prev), 2) if prev else None,
            "chg_pct": round((float(p) / float(prev) - 1) * 100, 2) if prev else None,
            "time": datetime.fromtimestamp(t, NY).strftime("%m/%d %H:%M") if t else None, "src": "야후"}


def parse_yahoo_daily(txt):
    res = json.loads(txt)["chart"]["result"][0]
    ts, q = res.get("timestamp") or [], res["indicators"]["quote"][0]
    tz = res.get("meta", {}).get("exchangeTimezoneName", "America/New_York")
    from zoneinfo import ZoneInfo
    z = ZoneInfo(tz)
    rows = []
    for i, t in enumerate(ts):
        c, h, lo = q["close"][i], q["high"][i], q["low"][i]
        if c is None or c <= 0:
            continue
        rows.append({"dt": datetime.fromtimestamp(t, z).strftime("%Y%m%d"), "cur_prc": f"{c:.4f}",
                     "high_pric": f"{(h or c):.4f}", "low_pric": f"{(lo or c):.4f}"})
    rows.sort(key=lambda r: r["dt"], reverse=True)                   # 키움처럼 최신이 앞
    return rows


# ----------------------------------------------------------------------------- 저널 (읽기 전용)
def read_journal(path):
    p = Path(str(path)).expanduser()
    out = {"intents": [], "rebases": {}, "skips": [], "error": None}
    if not p.exists():
        out["error"] = f"저널 없음: {p}"
        return out
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        out["intents"] = [dict(r) for r in con.execute("SELECT * FROM intents ORDER BY created_utc")]
        out["all_rebases"] = []
        for r in con.execute("SELECT strategy_id,created_utc,trading_day,shares,avg_cost,reason FROM rebases ORDER BY id"):
            out["rebases"][r["strategy_id"]] = dict(r)                   # 마지막 rebase 가 남는다
            out["all_rebases"].append(dict(r))
        since = (ny_now() - timedelta(days=10)).strftime("%Y%m%d")
        out["skips"] = [dict(r) for r in con.execute("SELECT * FROM skips WHERE trading_day>=? ORDER BY id DESC", (since,))]
        con.close()
    except Exception as exc:
        out["error"] = f"저널 읽기 실패: {type(exc).__name__} {exc}"
    return out


def ledger_of(st, rows, rebase):
    try:
        from .core.engine import ledger_position
        lp = ledger_position(st, rows, rebase)
        return {"shares": int(lp["shares"]), "avg_cost": f(lp["avg_cost"])}
    except Exception as exc:
        return {"shares": None, "avg_cost": None, "error": str(exc)}


def daily_pnl(objs, by_sid, all_rebases, days=30):
    """일별 매매 손익 (프로그램 장부 기준). 매도 체결 = 수량 x (체결가 - 그때 평균단가) 를 실현손익으로 더한다.
    평균단가는 실행 엔진 장부와 같은 이동평균(매수 때만 바뀜). 앱 수동 매매·입고(rebase)는 그 시점 수량/평단으로 맞추고 손익에 넣지 않는다.
    수수료·세금 미반영."""
    reb_by = {}
    for r in all_rebases:
        reb_by.setdefault(r["strategy_id"], []).append(r)
    agg = {}
    for sid, st in objs.items():
        ev = [("I", it["created_utc"], it) for it in by_sid.get(sid, []) if (it.get("filled_qty") or 0) > 0 and it.get("fill_price")]
        ev += [("R", r["created_utc"], r) for r in reb_by.get(sid, [])]
        if not ev:
            continue
        ev.sort(key=lambda x: (x[1], x[0] == "I"))
        sh = Decimal(st.initial_shares)
        avg = st.initial_cost if st.initial_shares else Decimal("0")
        for kind, _, x in ev:
            if kind == "R":
                sh, avg = Decimal(int(x["shares"])), Decimal(str(x["avg_cost"] or 0))
                continue
            q, px = Decimal(int(x["filled_qty"])), Decimal(str(x["fill_price"]))
            d = agg.setdefault(x["trading_day"], {"buy": Decimal(0), "sell": Decimal(0), "pnl": Decimal(0), "nb": 0, "ns": 0, "by": {}})
            if x["side"] == "BUY":
                avg = (avg * sh + px * q) / (sh + q) if sh + q > 0 else px
                sh += q
                d["buy"] += px * q; d["nb"] += 1
            else:
                qq = min(q, sh) if sh > 0 else q
                pl = qq * (px - avg) if sh > 0 else Decimal(0)
                sh = max(Decimal(0), sh - q)
                d["sell"] += px * q; d["ns"] += 1; d["pnl"] += pl
                b = d["by"].setdefault(sid, {"sym": st.symbol, "pnl": Decimal(0), "sell": Decimal(0)})
                b["pnl"] += pl; b["sell"] += px * q
    out = []
    for day in sorted(agg, reverse=True)[:days]:
        d = agg[day]
        out.append({"day": day, "buy": f(d["buy"]), "sell": f(d["sell"]), "pnl": f(d["pnl"]), "nb": d["nb"], "ns": d["ns"],
                    "fee_est": f((d["buy"] + d["sell"]) * Decimal("0.0025")),
                    "by": [{"id": k, "symbol": v["sym"], "pnl": f(v["pnl"]), "sell": f(v["sell"])} for k, v in d["by"].items()]})
    total = sum((agg[k]["pnl"] for k in agg), Decimal(0))
    return {"days": out, "total_realized": f(total), "since": min(agg) if agg else None}


def _closes_map(rows):
    out = {}
    for r in rows or []:
        try:
            c = Decimal(str(r["cur_prc"]).replace(",", "").strip().lstrip("+-"))
            if c > 0:
                out[str(r["dt"]).strip()] = c
        except Exception:
            pass
    days = sorted(out)
    if days:                                                            # 분할 보정 (실행기와 같은 방식)
        adj = _split_adjust([out[d] for d in days])
        out = dict(zip(days, adj))
    return out


def strategy_daily_pnl(st, intents, rebases, closes, today_key):
    """전략 하나의 일별 손익 (평가 기준) {YYYYMMDD: Decimal}.
    손익 = 그날 종가 평가액 - 전날 종가 평가액 - 그날 매수 체결금액 + 그날 매도 체결금액.
    앱 직접 매매·입고(rebase)로 바뀐 수량은 전날 종가로 들어오고 나간 것으로 보아 손익에 넣지 않는다. 수수료 미반영.
    오늘(진행 중) 봉은 쓰지 않는다."""
    ev = [("I", it["created_utc"], it) for it in intents if (it.get("filled_qty") or 0) > 0 and it.get("fill_price")]
    ev += [("R", r["created_utc"], r) for r in rebases]
    ev.sort(key=lambda x: (x[1], x[0] == "I"))
    days = [d for d in sorted(closes) if d < today_key]
    if not days:
        return {}, None
    flows = {}
    sh = int(st.initial_shares)
    first = None
    for kind, _, x in ev:
        d = x["trading_day"]
        first = d if first is None or d < first else first
        fl = flows.setdefault(d, {"cash": Decimal(0), "dsh": 0, "ext": 0})
        if kind == "R":
            new = int(x["shares"])
            fl["ext"] += new - sh                                       # 외부에서 들어오고 나간 수량
            sh = new
        else:
            q, px = int(x["filled_qty"]), Decimal(str(x["fill_price"]))
            if x["side"] == "BUY":
                fl["cash"] -= px * q; fl["dsh"] += q; sh += q
            else:
                fl["cash"] += px * q; fl["dsh"] -= q; sh -= q
    if first is None and not st.initial_shares:
        return {}, None
    out, held, prev_c = {}, int(st.initial_shares), None
    started = first is None
    # 이벤트 날짜가 종가 날짜에 없으면(휴장일 기록 등) 다음 종가 날짜로 넘긴다
    pend = sorted(flows)
    for d in days:
        if not started and first is not None and d < first:
            prev_c = closes[d]
            continue
        started = True
        cash, dsh, ext = Decimal(0), 0, 0
        while pend and pend[0] <= d:
            fl = flows[pend.pop(0)]
            cash += fl["cash"]; dsh += fl["dsh"]; ext += fl["ext"]
        c = closes[d]
        pc = prev_c if prev_c is not None else c
        start_val = (held + ext) * pc                                  # 외부 유입분은 전날 종가로 들어온 것으로
        held = held + ext + dsh
        pnl = held * c - start_val + cash
        if held or cash or ext or dsh:
            out[d] = pnl
        prev_c = c
    return out, first


def order_row(it):
    return {"day": it["trading_day"], "slot": it["slot"], "side": it["side"], "qty": it["qty"],
            "type": it["order_type"], "limit": f(it["limit_price"]), "state": it["state"],
            "state_ko": STATE_KO.get(it["state"], it["state"]), "filled": it["filled_qty"], "fill_price": f(it["fill_price"]),
            "symbol": it["symbol"]}


def read_arm(path):
    p = Path(str(path)).expanduser()
    try:
        tok = p.read_text().strip()
        until = tok.rsplit("_", 1)[-1]
        d = date(int(until[:4]), int(until[4:6]), int(until[6:8]))
        return {"until": d.isoformat(), "valid": d >= ny_now().date()}
    except Exception:
        return {"until": None, "valid": False}


# ----------------------------------------------------------------------------- 실행기 기록 (마지막 롱숏 판정)
_log_cache = {}


def _approx_last_window_day():
    """가장 최근 '마감 판정 시간대'가 있었던 뉴욕 평일 (공휴일은 무시한 근사)."""
    n = ny_now()
    d = n.date()
    if n.weekday() >= 5 or n.hour * 60 + n.minute < 15 * 60 + 20:
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.strftime("%Y%m%d")


def runner_signals(path, max_bytes=8_000_000):
    """실행기 로그 끝부분에서 전략별 마지막 롱숏 신호 {전략id: {signal, ema_fast, ema_slow, action, day}}.
    실행기는 마감 판정 시간대에만 신호를 남기므로 이것이 '실제로 주문 판단에 쓴 값'이다."""
    import os, re
    p = Path(str(path)).expanduser()
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p), st.st_mtime_ns, st.st_size)
    if _log_cache.get(str(p), (None,))[0] == key:
        return _log_cache[str(p)][1]
    with open(p, "rb") as fh:
        fh.seek(max(0, st.st_size - max_bytes))
        txt = fh.read().decode("utf-8", "replace")
    runs = re.split(r"(?m)^\[\s*$", txt)
    out = {}
    for chunk in reversed(runs[1:]):
        end = chunk.rfind("\n]")
        if end < 0:
            continue
        try:
            arr = json.loads("[" + chunk[:end + 2])
        except Exception:
            continue
        m = re.search(r'"intent_key": "[^"]*:(\d{8}):', chunk)
        for r in arr if isinstance(arr, list) else []:
            sid = r.get("strategy") if isinstance(r, dict) else None
            if not sid or sid in out:
                continue
            for sg in r.get("signals") or []:
                name = str(sg.get("signal", ""))
                if ("_SIGNAL_" in name or name.endswith("_WAIT_LONG_FIRST") or "_PAUSED" in name
                        or name.endswith("_PRICE_FILTER_NO_BUY")):
                    out[sid] = {"signal": name, "ema_fast": f(sg.get("ema_fast"), 2), "ema_slow": f(sg.get("ema_slow"), 2),
                                "action": sg.get("action"), "day": m.group(1) if m else None,
                                "day_approx": not m}
                    break
    approx = _approx_last_window_day()
    for v in out.values():
        if v["day"] is None:
            v["day"] = approx
    _log_cache[str(p)] = (key, out)
    return out


# ----------------------------------------------------------------------------- 지표
def daily_closes(rows, include_today):
    """(날짜, 종가, 고, 저) 오래된 순. 오늘 진행 중인 봉은 include_today 일 때만."""
    today = ny_now().date()
    bars = {}
    for r in rows or []:
        try:
            d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
            c = Decimal(str(r["cur_prc"]).replace(",", "").strip().lstrip("+-"))
        except Exception:
            continue
        if c <= 0 or (d >= today and not include_today):
            continue
        bars[d] = c
    days = sorted(bars)
    return days, [bars[d] for d in days]


def ema_series(closes, n):
    a, out, e = Decimal(2) / (n + 1), [], None
    for c in closes:
        e = c if e is None else a * c + (1 - a) * e
        out.append(e)
    return out


def ema_signal(rows, fast, slow, live=None, long_first_from=None):
    """롱숏 신호. live(장중 현재가)가 있으면 오늘 종가로 보고 붙인다 (실전 엔진과 같은 방식).
    장이 끝난 뒤에는 완결 봉만 사용 = '오늘 종가로 판정된 신호'."""
    is_open = market_open()
    days, closes = daily_closes(rows, include_today=not is_open)
    if len(closes) < max(30, slow * 3):
        return None
    base_days, base = list(days), list(closes)
    if live:
        days = days + [ny_now().date()]
        closes = closes + [Decimal(str(live))]
    adj = _split_adjust(closes)
    ef, es = ema_series(adj, fast), ema_series(adj, slow)
    af, as_ = Decimal(2) / (fast + 1), Decimal(2) / (slow + 1)
    # 전환가: 다음 판정 종가가 이 값보다 높으면 강세(롱), 낮거나 같으면 약세(숏)
    ref_f, ref_s = (ef[-2], es[-2]) if live else (ef[-1], es[-1])
    flip = ((1 - as_) * ref_s - (1 - af) * ref_f) / (af - as_)
    bull = ef[-1] > es[-1]
    seen, first = None, None
    if long_first_from:
        seen = False
        for d, a, b in zip(days, ef, es):
            if d >= long_first_from and a > b:
                seen, first = True, d.isoformat()
                break
    # 최근 신호 전환일
    flips = []
    for i in range(1, len(adj)):
        if (ef[i] > es[i]) != (ef[i - 1] > es[i - 1]):
            flips.append({"date": days[i].isoformat(), "to": "BULL" if ef[i] > es[i] else "BEAR"})
    n = 90
    series = [{"d": days[i].isoformat(), "c": f(adj[i]), "f": f(ef[i], 3), "s": f(es[i], 3)}
              for i in range(max(0, len(adj) - n), len(adj))]
    last_close = adj[-1]
    return {"ema_fast": f(ef[-1], 3), "ema_slow": f(es[-1], 3), "bull": bull,
            "gap_pct": f((ef[-1] / es[-1] - 1) * 100, 2), "price": f(last_close), "live": bool(live),
            "last_bar": base_days[-1].isoformat(), "flip_price": f(flip),
            "flip_dist_pct": f((flip / last_close - 1) * 100, 2) if last_close else None,
            "bull_seen_since": seen, "first_bull_date": first, "recent_flips": flips[-6:][::-1], "series": series}


def trend_info(rows):
    """일반 전략용 추세 지표 (실전 엔진의 compute_trend 와 같은 계산)."""
    t = compute_trend(rows, ny_now().date(), min_bars=60, max_stale_days=3650)
    if not t:
        return None
    closes = [c for _, c in t["closes"]]
    e20, e60 = ema_series(closes, 20), ema_series(closes, 60)
    dts = [d for d, _ in t["closes"]]
    n = 120
    series = [{"d": f"{dts[i][:4]}-{dts[i][4:6]}-{dts[i][6:]}", "c": f(closes[i]), "f": f(e20[i], 3), "s": f(e60[i], 3)}
              for i in range(max(0, len(closes) - n), len(closes))]
    stale = (ny_now().date() - date.fromisoformat(t["last_date"])).days > 5
    return {"stale": stale, "previous_close": f(t["previous_close"]), "ema20": f(t["ema20"], 3), "ema60": f(t["ema60"], 3),
            "rsi14": f(t["rsi14"], 1), "macd": f(t["macd"], 3), "macd_signal": f(t["macd_signal"], 3),
            "sma200": f(t["sma200"]), "last_date": t["last_date"], "series": series}


# ----------------------------------------------------------------------------- 수집
def doc_of(st):
    import sys
    mod = sys.modules.get(type(st).__module__)
    d = (mod.__doc__ if mod else None) or (type(st).__doc__ or "")
    # 얇은 래퍼(nvda_pro 처럼 부모를 그대로 쓰는 파일)는 부모 설명도 붙인다
    for base in type(st).__mro__[1:3]:
        bm = sys.modules.get(base.__module__)
        if bm and bm is not mod and bm.__doc__ and len(d) < 900 and "BaseStrategy" not in base.__name__:
            d += "\n\n[공통 규칙: " + base.__module__.split(".")[-1] + ".py]\n" + bm.__doc__
            break
    return d.strip()


def kind_of(sid, sc, st):
    mod = str(sc.get("module", sid))
    if mod.endswith("nq60"):
        return "nq60"
    if hasattr(st, "long_side") and getattr(st, "signal_symbol", None):
        return "longshort"
    return "single"



# ----------------------------------------------------------------------------- 전략 요약 (매수/금액/사이클/익절/청산)
def _kst_window(start_ny, end_ny):
    """뉴욕 HH:MM~HH:MM -> 한국 시각 (오늘 날짜의 서머타임 반영)."""
    try:
        from zoneinfo import ZoneInfo
        d = ny_now().date()
        def conv(hm):
            h, m = map(int, str(hm).split(":"))
            return datetime(d.year, d.month, d.day, h, m, tzinfo=NY).astimezone(ZoneInfo("Asia/Seoul")).strftime("%H:%M")
        return f"{start_ny}~{end_ny} NY (한국 {conv(start_ny)}~{conv(end_ny)})"
    except Exception:
        return f"{start_ny}~{end_ny} NY"


def _close_window(p, a="a_before_close_min", e="a_end_before_close_min", s="a_start_ny", t="a_end_ny"):
    if p.get(a) is not None:
        return f"장 마감 {p.get(a)}분 전~{p.get(e, 10)}분 전 (조기폐장일 자동 조정)"
    return _kst_window(p.get(s, "15:30"), p.get(t, "15:50"))


def _won(v):
    try:
        return f"₩{int(Decimal(str(v))):,}"
    except Exception:
        return str(v)


def summarize(sid, sc, st, kind):
    """화면용 전략 요약. 값은 설정(params)과 전략 클래스 기본값에서 읽는다. 세부 규칙의 원문은 전략 파일 설명 참고."""
    p = sc.get("params", {}) or {}
    mod = str(sc.get("module", sid)).split(".")[-1]
    out = []
    add = lambda k, v: out.append({"k": k, "v": v})
    fx = p.get("fx_krw_per_usd", "1400")
    if kind == "longshort":
        long_side = getattr(st, "long_side", True)
        add("전략 유형", f"롱숏 전환 ({'롱' if long_side else '숏'} 쪽) · 신호 {st.signal_symbol} EMA{st.ema_fast}/EMA{st.ema_slow}")
        pf = p.get("price_filter") is True                           # [2026-12-06] 현재가가 EMA 빠른선 바깥일 때만 매수
        add("매수 조건", ((f"{st.signal_symbol} 현재가 > EMA{st.ema_fast} > EMA{st.ema_slow} (상승)" if pf else f"EMA{st.ema_fast} > EMA{st.ema_slow} (상승)")
                         if long_side else
                         (f"{st.signal_symbol} 현재가 < EMA{st.ema_fast} ≤ EMA{st.ema_slow} (하락)" if pf else f"EMA{st.ema_fast} ≤ EMA{st.ema_slow} (하락/중립)"))
            + f"인 날 매일 LOC 매수 @ 매도호가 × {p.get('a_ref_multiplier', '1.10')}"
            + (f" · 롱 우선 시작 {p.get('long_first_from')}부터" if p.get("long_first") else "")
            + (f" · 롱({sc.get('wait_for_long')})이 한 번 산 뒤부터" if sc.get("wait_for_long") else ""))
        if p.get("a_budget_krw"):
            amt = f"1회 {_won(p['a_budget_krw'])} 안에서 살 수 있는 최대 주수 (환율 {fx})"
            if p.get("min_qty"):
                amt += f", 최소 {p['min_qty']}주"
        elif not long_side and p.get("budget_signal_shares") is not None:
            amt = f"{st.signal_symbol} {p.get('budget_signal_shares', 1)}주 가격 안에서 살 수 있는 최대 주수"
        else:
            amt = f"{p.get('a_qty', 2)}주 고정"
        add("1회 주문 금액", amt)
        add("사이클", "없음 — 신호가 유지되는 동안 매일 1회 매수" + (" (현재가가 EMA 빠른선 안쪽인 날은 건너뜀, 전환은 그대로)" if pf else ""))
        add("익절", "없음 (tp_enabled=false)" if p.get("tp_enabled") is False else
            f"장중 5분마다 매도호가 ≥ 평단 × {p.get('tp_multiplier', '1.12')} 이면 보유 전량 · 익절한 날은 이후 매수/전환 없음")
        ex = f"반대 신호가 나온 날 보유 전량 매도 @ 매수호가 × {p.get('flip_sell_multiplier', '0.97')}"
        if hasattr(st, "paused"):
            ex += f" · {st.signal_symbol} 1주가 예산({_won(p.get('pause_budget_krw', p.get('a_budget_krw', '450000')))})을 넘으면 정지·홀딩, 홀딩 중 일목 전환선/구름 하단 이탈 시 전량 매도"
        add("청산", ex)
        add("판정 시각", _close_window(p))
    elif kind == "nq60":
        add("전략 유형", "NQ60 — 나스닥100 시총 상위 60 추세 추종 (터틀식 분할)")
        add("매수 조건", f"전날 종가가 EMA20 상향 돌파 → 다음날 마감 전 현재가가 EMA20·EMA{p.get('trend_ema', 55)} 위면 1차 LOC "
                        f"(그룹 하루 최대 {p.get('group_max_entries', 2)}건) · 추가: 직전 매수가 + {p.get('add_k', '0.5')}N 이상이면 {p.get('max_units', 4)}차까지")
        add("1회 주문 금액", f"차수마다 {_won(p.get('unit_krw', '500000'))} 안 최대 주수 · 1주 > {_won(p.get('max_price_krw', '500000'))} 종목은 매수 없음")
        add("사이클", "없음 (차수 1~" + str(p.get("max_units", 4)) + ")")
        add("익절", "없음 (추세 이탈 시 청산)")
        add("청산", f"손절: 차수별 매수가 − {p.get('stop_k', '3')}N 이하 그 차수만 매도 · 청산: 마감 전 현재가 < EMA{p.get('exit_ema', 10)} 이면 전량")
        add("판정 시각", _close_window(p) + f" · 추가/손절은 장중 5분마다 ({p.get('add_start_ny', '09:35')} NY 이후)")
    elif "tiers" in p:
        add("전략 유형", "VIX 분할매수 — 평소엔 안 사고 VIX 급등 때만")
        add("매수 조건", f"마감 전 VIX가 단계 {'/'.join(map(str, p.get('tiers', [])))} 이상이면 아직 안 산 단계 매수 (단계별 1회) @ 매도호가 × {p.get('buy_multiplier', '1.03')}")
        add("1회 주문 금액", f"단계마다 {_won(p.get('tier_budget_krw', 1000000))} (환율 {p.get('fx_krw_per_usd', '1450')})")
        add("사이클", "전량 매도로 사이클 종료 → 다음 급등 때 1단계부터")
        add("익절", "없음")
        add("청산", f"마감 전 VIX ≤ {p.get('exit_vix', '15')} 이면 보유 전량 @ 매수호가 × {p.get('exit_sell_multiplier', '0.97')}")
        add("판정 시각", _close_window(p))
    elif "golden_qty" in p:
        add("전략 유형", "SCHD MACD 회차 적립")
        add("매수 조건", f"MACD({p.get('macd_fast', 12)},{p.get('macd_slow', 26)},{p.get('macd_signal', 9)}) 크로스 구간별 회차 수량을 다음날 시초가 지정가(매도호가 × {p.get('o_ref_multiplier', '1.03')})로 매수")
        add("1회 주문 금액", f"골든크로스 회차 {p.get('golden_qty')} 주 이후 {p.get('golden_tail_qty', 0)}주 / 데드크로스 회차 {p.get('dead_qty')} 주 이후 {p.get('dead_tail_qty', 0)}주"
                          + (f" · 데드 구간 MACD<0 이면 +1주({p.get('dead_zero_filter')})" if p.get("dead_zero_filter") not in (None, "off") else ""))
        add("사이클", "크로스가 바뀔 때마다 새 1회차")
        add("익절", "없음")
        add("청산", "꺼짐 — 적립만" if p.get("exit_enabled") is False else "청산 규칙 켜짐 (전략 설명 참고)")
        add("판정 시각", _kst_window(p.get("o_start_ny", "09:30"), p.get("o_end_ny", "09:45")))
    else:
        cyc = getattr(st, "cycle_len", None)
        resets = getattr(st, "tp_resets_cycle", False)
        add("전략 유형", f"{getattr(st, 'label', sid.upper())} — A(마감 LOC) + B(평단 아래 지정가) 사이클 매수")
        cond = []
        if p.get("first_entry_gate") is False:
            cond.append("첫 진입 조건 없음")
        elif p.get("rsi_min") is not None:
            cond.append(f"맨 처음 1회차만 MACD>시그널 + RSI {p.get('rsi_min')}~{p.get('rsi_max')}")
        if p.get("macd_gate") or mod == "soxl_qld" and p.get("first_entry_macd_gate", True) is not False:
            cond.append("새 사이클 1회차는 MACD>시그널일 때만")
        if p.get("b_ma_filter"):
            cond.append("B는 200일선 위에서만")
        add("매수 조건", f"A: 매일 LOC @ 매도호가 × {p.get('a_ref_multiplier', '1.10')} · B: 2회차부터 {p.get('b_start_ny', '09:45')} NY 이후 지정가 @ 평단 − ${p.get('b_below_avg_usd', '1.00')}"
            + (" · " + " · ".join(cond) if cond else ""))
        if p.get("order_budget_krw"):
            amt = f"A·B 각각 {_won(p['order_budget_krw'])} 안 최대 주수 (환율 {fx}) → 하루 최대 약 {_won(Decimal(str(p['order_budget_krw'])) * 2)}"
        elif p.get("max_buy_usd"):
            amt = f"A·B 각각 ${p['max_buy_usd']} 안 최대 주수 → 하루 최대 약 ${Decimal(str(p['max_buy_usd'])) * 2}"
        else:
            dq = 1 if mod in ("qqqm", "nvda", "ant") else 5
            a, b = p.get("a_qty", dq), p.get("b_qty", p.get("a_qty", dq))
            amt = f"A {a}주 · B {b}주 고정" + (f" (1회차 {p['first_qty']}주)" if p.get("first_qty") else "")
        if sc.get("max_order_notional_usd"):
            amt += f" · 1건 한도 ${sc['max_order_notional_usd']}"
        if sc.get("max_total_invested_krw"):
            amt += f" · 총 매입 한도 {_won(sc['max_total_invested_krw'])}"
        add("1회 주문 금액", amt)
        if cyc:
            add("사이클", f"1사이클 {cyc}회 (첫 자동매수일 = 1회차, {cyc}회 다음 거래일이 새 1회차)" + (" · 익절 체결 시 다음 거래일 새 사이클" if resets else " · 익절해도 회차 유지"))
        tpm = p.get("tp_multiplier", "1.25" if mod in ("qqqm", "nvda", "ant") else "1.12" if resets else "1.30")
        if resets:
            add("익절", f"{p.get('s_start_ny', '09:30')} NY 이후 지정가 @ 평단 × {tpm} 에 보유 전량")
        else:
            fr = Decimal(str(p.get("tp_sell_fraction", "0.20")))
            add("익절", f"{p.get('s_start_ny', '09:30')} NY 이후 지정가 @ 평단 × {tpm} 에 보유의 {int(fr * 100)}% (내림, {int(1 / fr) if fr else '-'}주 미만이면 없음) · 사이클당 1회 · 익절한 날은 이후 매수 없음")
        ex, sep = [], []                                                    # sep: 청산 줄 밖에 따로 보여 줄 행 (라벨, 내용)
        try:
            if hasattr(st, "_exit_on") and st._exit_on():
                sell_txt = (f"보유의 {float(p.get('exit_sell_ratio', '0.5')) * 100:g}% (내림, 최소 1주)" if hasattr(st, "_exit_qty") else "전량")
                w = (f"마감 {p.get('exit_before_close_min')}분 전~{p.get('exit_end_before_close_min', 10)}분 전"
                     if p.get("exit_before_close_min") is not None else "마감 30분 전~10분 전")
                ex.append(f"{w} EMA{p.get('exit_ema_fast', 20)} > EMA{p.get('exit_ema_slow', 60)} 이고 현재가 < EMA{p.get('exit_ema_fast', 20)} 이면 미체결 취소 후 {sell_txt} 매도 @ 매수호가 × {p.get('exit_sell_multiplier', '0.97')} "
                          + ("(사이클당 1회 · 청산 뒤에는 조건이 계속 맞아도 평소대로 A/B 매수 · 회차 유지)" if p.get("exit_once_per_cycle") is not False else "(회차 유지)"))
        except Exception:
            pass
        try:
            if hasattr(st, "_ema_sell_on") and mod in ("tqqq_qld", "soxl_qld", "qld", "spcx_qld", "ant_qld", "qld_new", "usd_qld", "tsll_qld", "spch_qld"):
                _pw = (f"마감 {p.get('exit_before_close_min')}분 전~{p.get('exit_end_before_close_min', 10)}분 전" if p.get("exit_before_close_min") is not None
                       else ("마감 25분 전~10분 전" if hasattr(st, "_exit_window") else "마감 30분 전~10분 전"))
                sep.append(("매도1·2·3 조건", ("[켜짐] " if st._ema_sell_on() else "[꺼짐 - 현재 적용 안 됨, params.ema_sell_enabled=true 로 켬] ") + f"EMA20>EMA60 상승 구간에서 {_pw}, 오늘 시가가 EMA5 위 -> 현재가<EMA5 이면 보유 10% / 시가 EMA10~EMA5 -> 현재가<EMA10 이면 20% / 시가 EMA20~EMA10 -> 현재가<EMA20 이면 20% 매도 (각각 사이클당 1회, 청산 우선, 매도한 날 A 매수 없음)"))
        except Exception:
            pass
        try:
            if mod == "soxl_qld" and hasattr(st, "_stop_on"):
                sep.append(("손절", ("[켜짐] " if st._stop_on() else "[꺼짐 - 현재 적용 안 됨, params.stop_loss_enabled=true 로 켬] ")
                          + "손절가 = 사이클 첫 매수 체결일 저가와 그 전 거래일 저가 중 낮은 값 (그 사이클 동안 유지) · 첫 매수 체결일 다음 거래일부터 정규장 중 현재가가 손절가보다 낮으면 "
                            "미체결 주문 전부 취소 후 보유 전량 매도 @ 매수호가 × 0.97 · 손절한 날은 A/B/익절/매도1·2·3 주문 없음 · 손절 매도 체결 뒤 다음 거래일부터 새 1회차(MACD 골든크로스일 때 A부터)"))
            elif hasattr(st, "_stop_on") and st._stop_on():
                ex.append("손절: 사이클 첫 매수일·전일 저가 중 낮은 값 아래로 내려오면 전량")
        except Exception:
            pass
        if p.get("stop_loss_enabled") is True and mod in ("tsll", "metu"):
            ex.append(f"손절: 현재가 ≤ 평단 × {p.get('stop_loss_multiplier', '0.75')} 이면 전량")
        add("청산", " · ".join(ex) if ex else "없음 (사이클 끝에도 홀딩)")
        for _lbl, _txt in sep:
            add(_lbl, _txt)
        try:
            if hasattr(st, "_ema_sell_on") and mod in ("tqqq_qld", "soxl_qld", "qld", "spcx_qld", "ant_qld", "qld_new", "usd_qld", "tsll_qld", "spch_qld"):
                sym = str(getattr(st, "symbol", "") or "").upper()
                if sym == "SOXL":
                    body = ("2026년에 가장 효과가 컸습니다 (SOXL 기준 수익률 105% 대 88%, 손익 $22,333 대 $21,558, 최대낙폭 $27,412 대 $36,817 — 매도1·2·3이 없을 때보다 수익도 크고 낙폭도 작음) · "
                            "단점은 그 밖의 해에 수익을 덜 가져간다는 것 (2023년 수익률 52.1% 대 54.7%, 2025년 48.9% 대 53.1%, 2024년은 손실 -10.9% 대 -11.1%로 거의 같음) · "
                            "2023~2026년 합계로는 수익률 39.7% 대 45.4%로 줄고 최대낙폭 이점은 거의 없음 · 기준: SOXL 일봉 백테스트, 익절 1.15 + 청산 50% 현재 규칙 대비, 1회 주문 50만원, 종가 근사")
                elif sym == "SPCX":
                    body = ("SPCX는 상장 후 일봉이 약 100일뿐이라 백테스트로 효과를 판단하기 어렵습니다 (2026-09-08~ 약 50거래일 기준 매도1·2·3 있음 수익률 -10% / 없음 -10%, 사실상 같음) · "
                            "다른 종목(TQQQ·SOXL·QLD) 결과는 하락 구간 낙폭을 줄이고 상승장 손익($)을 덜 가져가는 경향 · 기준: SPCX 일봉 백테스트, 종가 근사")
                elif sym == "ANT":
                    body = ("ANT는 일봉 데이터가 거의 없어 백테스트로 효과를 판단할 수 없습니다 · "
                            "다른 종목(TQQQ·SOXL·QLD) 결과는 하락 구간 낙폭을 줄이고 상승장 손익($)을 덜 가져가는 경향 · 기준: 다른 종목 일봉 백테스트")
                elif sym == "SPCH":
                    body = ("SPCH는 백테스트용 일봉 자료가 없어 효과를 판단할 수 없습니다 · "
                            "다른 종목(TQQQ·SOXL·QLD·TSLL) 결과는 하락 구간 낙폭을 줄이고 상승장 손익($)을 덜 가져가는 경향 · 기준: 다른 종목 일봉 백테스트")
                elif sym == "TSLL":
                    body = ("하락한 해에 효과가 큽니다 (TSLL 기준 2023~2026년 연속 운용 손익 $329,901 대 $269,285, 수익률 78.6% 대 61.9%, 최대낙폭 $188,030 대 $225,424 — 매도1·2·3이 없을 때보다 낙폭 약 17% 감소) · "
                            "약세인 2026년에도 손익 $9,190 대 -$647로 플러스 · 단점은 2024년에 수익을 덜 가져간다는 것 (손익 $166,465 대 $180,306, 수익률 50.5% 대 54.7%) · "
                            "기준: TSLL 일봉 백테스트, 익절 1.15 + 청산 50% 현재 규칙 대비, 1회 주문 250만원, 종가 근사 · 변동성이 매우 커서 투입 원금이 크게 쌓일 수 있음")
                elif sym == "USD":
                    body = ("수익률은 줄지만 낙폭도 줄고 2026년에 더 좋았습니다 (USD 기준 2026년 수익률 10.6% 대 7.7%, 손익 $1,006 대 $758, 최대낙폭 $6,968 대 $7,845 — 매도1·2·3이 없을 때보다 낙폭 약 11% 감소) · "
                            "단점은 상승장에서 손익($)을 덜 가져간다는 것 (2023년 $5,513 대 $6,079, 2025년 $13,072 대 $14,668, 2024년은 수익률 55.2% 대 51.7%로 오히려 높고 손익은 $4,381 대 $4,586) · "
                            "2023~2026년 합계로는 손익 $27,485 대 $30,363, 수익률 117.0% 대 124.9%, 최대낙폭 $8,612 대 $9,202 · 기준: USD 일봉 백테스트, 익절 1.15 + 청산 50% 현재 규칙 대비, 1회 주문 25만원, 종가 근사")
                elif sym == "QLD":
                    body = ("수익률은 거의 그대로이고 낙폭이 줄어듭니다 (QLD 기준 2023~2026년 연속 운용 수익률 82.7% 대 83.1%, 최대낙폭 $7,203 대 $8,552 — 매도1·2·3이 없을 때보다 낙폭 약 16% 감소) · "
                            "2026년에는 손익 $5,519 대 $5,119, 수익률 18.9% 대 16.9%로 더 좋았음 · 단점은 상승장에서 손익($)을 덜 가져간다는 것 (2023년 $8,422 대 $8,862, 2025년 $9,907 대 $11,490, 4년 합계 $29,067 대 $31,893) · "
                            "기준: QLD 일봉 백테스트, 익절 1.15 + 청산 50% 현재 규칙 대비, 1회 주문 50만원, 종가 근사")
                else:
                    body = ("약세인 2026년에도 흔들리지 않았습니다 (TQQQ 기준 수익률 32%, 손익 $9,885 — 매도1·2·3이 없을 때 $9,333보다 오히려 크고 최대낙폭도 작음) · "
                            "단점은 상승장(2023~2024년)에서 수익을 덜 가져간다는 것 (2023년 수익률 45.5% 대 48.4%, 2024년 37.9% 대 40.6%) · "
                            "2025년도 수익이 줄었음 (32.6% 대 36.5%) · 기준: TQQQ 일봉 백테스트, 익절 1.15 + 청산 50% 현재 규칙 대비, 종가 근사")
                add("매도1·2·3 특징", ("[켜짐] " if st._ema_sell_on() else "[꺼짐] ") + body)
        except Exception:
            pass
        add("판정 시각", "A " + _close_window(p) + f" · B {p.get('b_start_ny', '09:45')} NY 이후 · 익절 {p.get('s_start_ny', '09:30')} NY 이후")
    # 매도 관련 행(익절·청산·손절·매도1·2·3) 맨 앞에 [켜짐](초록)/[꺼짐](빨강) 표시
    _sell_on = bool(sc.get("sell_enabled"))
    for _r in out:
        if not (_r["k"] in ("익절", "청산", "손절") or _r["k"].startswith("매도1·2·3")):
            continue
        _v = str(_r["v"])
        _flag = None                                    # None: 표시 안 함
        if _v.startswith("[켜짐] "):
            _flag, _v = "켜짐", _v[5:]
        elif _v.startswith("[꺼짐 - 현재 적용 안 됨"):
            _flag, _v = "꺼짐", _v[_v.index("] ") + 2:]
        elif _v.startswith("[꺼짐] "):
            _flag, _v = "꺼짐", _v[5:]
        elif not _v.startswith(("없음", "꺼짐")):
            _flag = "켜짐"
        if not _sell_on and _flag is not None:
            _flag = "꺼짐"
        if _flag:
            _r["v"] = f"[{_flag}] " + _v
    if not sc.get("sell_enabled"):
        add("주의", "매도가 꺼져 있어 익절·청산 주문이 나가지 않습니다 (sell_enabled=false)")
    return out



def nq30_rules():
    """NQ30 실매매 수량·한도: strategy.py StrategyConfig 기본값 + live.py LIVE_CFG 덮어쓰기 (코드는 실행하지 않고 읽기만)."""
    import ast
    vals = {}
    try:
        for node in ast.parse((NQ30_DIR / "strategy.py").read_text()).body:
            if isinstance(node, ast.ClassDef) and node.name == "StrategyConfig":
                for s in node.body:
                    if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name) and s.value is not None:
                        try:
                            vals[s.target.id] = ast.literal_eval(s.value)
                        except Exception:
                            pass
        for node in ast.parse((NQ30_DIR / "live.py").read_text()).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "LIVE_CFG" for t in node.targets):
                v = node.value
                if isinstance(v, ast.Call):
                    for kw in v.keywords:
                        try:
                            vals[kw.arg] = ast.literal_eval(kw.value)
                        except Exception:
                            pass
                elif isinstance(v, ast.Dict):
                    vals.update(ast.literal_eval(v))
    except Exception as exc:
        return {"error": str(exc)}
    keys = ("buy_qty", "sell_qty", "max_buy_usd", "b1_max_price", "stop_loss_pct", "rsi_buy", "rsi_sell", "s3_line", "b25_qty")
    return {k: (list(vals[k]) if isinstance(vals[k], tuple) else vals[k]) for k in keys if k in vals}


def kr_inverse_paper(cfg):
    """모의 테스트 저널(qt/krinv/paper.py 가 장 마감 뒤 하루 한 줄 씀)을 읽어 요약. 읽기만 한다."""
    info = cfg.get("paper") or {}
    path = Path(os.path.expanduser(info.get("journal") or "~/stock_quant/kr_inverse_paper/paper.jsonl"))
    out = {"start": info.get("start"), "runner": info.get("runner"), "file": str(path), "rows": []}
    if not path.exists():
        out["note"] = "아직 기록 없음 (첫 계산은 모의 시작일 장 마감 뒤)"
        return out
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    rows.sort(key=lambda r: r.get("date", ""))
    rets = [r["ret_pct"] for r in rows if r.get("signal") and isinstance(r.get("ret_pct"), (int, float))]
    comp = 1.0
    for x in rets:
        comp *= 1 + x / 100
    out.update(days=len(rows), signals=sum(1 for r in rows if r.get("signal")), trades=len(rets),
               wins=sum(1 for x in rets if x > 0),
               win_pct=round(100 * sum(1 for x in rets if x > 0) / len(rets)) if rets else None,
               avg_pct=round(sum(rets) / len(rets), 2) if rets else None,
               compound_pct=round((comp - 1) * 100, 2) if rets else None,
               worst_pct=min(rets) if rets else None, best_pct=max(rets) if rets else None,
               first=rows[0].get("date") if rows else None, last=rows[-1].get("date") if rows else None,
               rows=list(reversed(rows))[:60])
    return out


def kr_inverse():
    """KR 인버스(QQQ 15분 급락) 전략: 규칙·백테스트 파일과 모의 테스트 저널을 읽기만 한다."""
    try:
        cfg = json.loads(KRINV_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}", "file": str(KRINV_FILE)}
    try:
        cfg["paper_result"] = kr_inverse_paper(cfg)
    except Exception as exc:
        cfg["paper_result"] = {"error": f"{type(exc).__name__}: {exc}"}
    return cfg


class Collector:
    def __init__(self, use_broker=True):
        self.use_broker = use_broker
        self.brokers = {}
        self.lock = threading.Lock()
        self.data, self.at = None, 0
        self.detail_cache = {}

    def broker(self, profile):
        if profile not in self.brokers:
            self.brokers[profile] = Broker(profile, self.use_broker)
        return self.brokers[profile]

    def get(self, refresh=False):
        with self.lock:
            if refresh and time.time() - getattr(self, "_last_refresh", 0) < 30:
                refresh = False                                         # 새로고침 연타 방지: 30초 안에 다시 누르면 받아 둔 값
            if refresh:
                self._last_refresh = time.time()
                for b in self.brokers.values():
                    b.clear()
                self.detail_cache.clear()
            if refresh or not self.data or time.time() - self.at > CACHE_SEC:
                self.data, self.at = self.collect(), time.time()
            return self.data

    def collect(self):
        for b in self.brokers.values():                                 # 일봉 상황 요약은 매번 새로
            b.candle_fallback, b.candle_missing = set(), set()
        out = {"generated_kst": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
               "ny": ny_now().strftime("%Y-%m-%d %H:%M (%a)"), "market_open": market_open(), "accounts": []}
        for key, label, path in ACCOUNTS:
            try:
                out["accounts"].append(self.account(key, label, path))
            except Exception as exc:
                out["accounts"].append({"key": key, "label": label, "error": f"{type(exc).__name__}: {exc}",
                                        "trace": traceback.format_exc()[-1500:], "strategies": [], "pairs": []})
        return out

    def account(self, key, label, path):
        cfg = json.loads(Path(path).read_text())
        gl = cfg.get("global", {})
        br = self.broker(gl.get("profile", "quant_bin"))
        jn = read_journal(gl.get("journal_path", f"~/stock_quant/qt_state{'_k2' if key == 'k2' else ''}/journal.sqlite3"))
        bal, cash = br.balance(), br.cash()
        by_sid = {}
        for it in jn["intents"]:
            by_sid.setdefault(it["strategy_id"], []).append(it)
        skips_by = {}
        for s in jn["skips"]:
            skips_by.setdefault(s["strategy_id"], []).append(
                {"day": s["trading_day"], "slot": s["slot"], "reason": s["reason"], "side": s["side"], "qty": s["qty"],
                 "price": f(s["price"]), "detail": s["detail"]})
        stop_file = Path(str(gl.get("stop_file", "~/stock_quant/STOP"))).expanduser()
        acc = {"key": key, "label": label, "profile": gl.get("profile"), "config": str(path),
               "arm": read_arm(gl.get("arm_file", "")), "stop": stop_file.exists() or (ROOT / "STOP").exists(),
               "cash_usd": cash, "journal_error": jn["error"], "strategies": [], "pairs": [], "errors": br.errors,
               "notes": [],
               "holdings": []}
        objs = {}
        try:
            from .core.broker import XnysSession
            from .report import cycle_view
            sessions = XnysSession()
        except Exception:
            sessions = cycle_view = None
        for sid, sc in cfg.get("strategies", {}).items():
            s = {"id": sid, "symbol": str(sc.get("symbol", "")).upper(), "exchange": sc.get("exchange", "NASDAQ"),
                 "enabled": bool(sc.get("enabled")), "sell_enabled": bool(sc.get("sell_enabled")),
                 "module": sc.get("module", sid), "params": sc.get("params", {}),
                 "limits": {k: sc.get(k) for k in ("max_order_notional_usd", "max_total_invested_krw", "cycle_len",
                                                     "history_start", "auto_rebase_manual_sell", "wait_for_long", "group")
                            if sc.get(k) is not None}}
            try:
                st = load_strategy(sid, sc)
                objs[sid] = st
                s["label"] = getattr(st, "label", sid.upper())
                s["kind"] = kind_of(sid, sc, st)
                s["doc"] = doc_of(st)
                s["cycle_len"] = getattr(st, "cycle_len", None)
                try:
                    s["summary"] = summarize(sid, sc, st, s["kind"])
                except Exception as exc:
                    s["summary"] = [{"k": "요약 실패", "v": str(exc)}]
            except Exception as exc:
                s["kind"], s["doc"], s["label"] = "single", f"전략 불러오기 실패: {exc}", sid.upper()
                st = None
            rows = by_sid.get(sid, [])
            s["ledger"] = ledger_of(st, rows, jn["rebases"].get(sid)) if st else {"shares": None}
            s["last_rebase"] = jn["rebases"].get(sid)
            s["orders"] = [order_row(it) for it in rows[-25:]][::-1]
            s["n_orders"] = len(rows)
            s["skips"] = skips_by.get(sid, [])[:10]
            s["cycle_text"] = None
            if st is not None and sessions is not None and s["kind"] == "single" and s.get("cycle_len") and rows:
                try:
                    txt = cycle_view(st, sc, rows, ny_now(), sessions)[0]
                    s["cycle_text"] = txt.replace("[회차] ", "") if txt else None
                except Exception:
                    pass
            s["first_buy"] = next((it["trading_day"] for it in rows if it["side"] == "BUY" and it["state"] in SENT), None)
            row = (bal or {}).get(s["symbol"])
            s["broker"] = None if bal is None else ({"qty": 0} if row is None else {
                "qty": int(f(row.get("poss_qty"), 0) or 0), "avg": f(row.get(sc.get("avg_cost_field") or "frgn_stk_book_uv")),
                "now": f(row.get("now_pric")), "eval": f(row.get("evlt_amt")), "pl": f(row.get("pl_amt")),
                "pl_rt": f(row.get("pl_rt")), "eval_krw": f(row.get("evlt_amt_krw"), 0)})
            try:
                if st and s["ledger"].get("shares") is not None and hasattr(st, "sell_status"):
                    s["sell_status"] = st.sell_status(s["ledger"]["shares"], Decimal(str(s["ledger"]["avg_cost"] or 0)),
                                                      False, s["sell_enabled"])
            except Exception:
                s["sell_status"] = None
            acc["strategies"].append(s)
        # 현재가: 보유 종목은 키움 잔고의 현재가, 나머지는 야후
        want = {s["symbol"] for s in acc["strategies"] if s["kind"] != "nq60" or (s["ledger"] or {}).get("shares")}
        yq = br.quotes(want)
        prices = {}
        for sym in want:
            row = (bal or {}).get(sym)
            kp = f(row.get("now_pric")) if row else None
            if kp:
                q = dict(yq.get(sym) or {})
                q.update({"p": kp, "src": "키움"})
                if q.get("prev"):
                    q["chg_pct"] = round((kp / q["prev"] - 1) * 100, 2)
                prices[sym] = q
            elif sym in yq:
                prices[sym] = yq[sym]
        for st_ in acc["strategies"]:
            st_["price"] = prices.get(st_["symbol"])
        acc["prices"] = prices
        try:
            rlog = gl.get("runner_log", "~/stock_quant/qt_runner_k2.log" if key == "k2" else "~/stock_quant/qt_runner.log")
            self.engine_sig = runner_signals(rlog)
        except Exception:
            self.engine_sig = {}
        acc["pairs"] = self.pairs(cfg, objs, acc["strategies"], by_sid, jn["rebases"], br)
        try:
            acc["daily_pnl"] = daily_pnl(objs, by_sid, jn.get("all_rebases", []))
        except Exception as exc:
            acc["daily_pnl"] = {"error": f"{type(exc).__name__}: {exc}", "days": []}
        if bal:
            for sym, r in sorted(bal.items()):
                acc["holdings"].append({"symbol": sym, "qty": int(f(r.get("poss_qty"), 0) or 0),
                                        "avg": f(r.get("frgn_stk_book_uv")), "now": f(r.get("now_pric")),
                                        "eval": f(r.get("evlt_amt")), "pl": f(r.get("pl_amt")), "pl_rt": f(r.get("pl_rt"))})
        acc["notes"] = br.candle_summary()
        if key == "bin":
            acc["nq30"] = self.nq30()
            acc["krinv"] = kr_inverse()
        return acc

    def pairs(self, cfg, objs, strategies, by_sid, rebases, br):
        smap = {s["id"]: s for s in strategies}
        groups = {}
        for sid, st in objs.items():
            if smap[sid]["kind"] != "longshort":
                continue
            groups.setdefault(st.signal_symbol, {}).setdefault("long" if st.long_side else "short", []).append(sid)
        out = []
        for sig, g in groups.items():
            for lid in g.get("long", [None]):
                sids = [x for x in g.get("short", [])] or [None]
                for shid in sids[:1]:
                    out.append(self.pair(sig, lid, shid, objs, smap, by_sid, rebases, br))
        out.sort(key=lambda p: (not p["enabled"], p["signal_symbol"]))
        return out

    def pair(self, sig, lid, shid, objs, smap, by_sid, rebases, br):
        lst, sst = objs.get(lid), objs.get(shid)
        ref = lst or sst
        L, S = smap.get(lid), smap.get(shid)
        p = {"id": f"pair:{lid}:{shid}", "signal_symbol": sig, "signal_exchange": ref.signal_exchange,
             "long": lid, "short": shid, "long_symbol": L and L["symbol"], "short_symbol": S and S["symbol"],
             "enabled": bool((L and L["enabled"]) or (S and S["enabled"])),
             "both_enabled": bool(L and L["enabled"] and S and S["enabled"]),
             "ema_fast": ref.ema_fast, "ema_slow": ref.ema_slow}
        params = {**(S["params"] if S else {}), **(L["params"] if L else {})}
        lf = getattr(lst, "long_first_from", None) if lst else None
        rows, src = br.candles(sig, ref.signal_exchange, pages=3)
        live = br.quote_mid(sig, ref.signal_exchange) if p["enabled"] else None
        sigv = ema_signal(rows, ref.ema_fast, ref.ema_slow, live=live, long_first_from=lf) if rows else None
        p["data_source"] = src
        stale_days = None
        if sigv:
            stale_days = (ny_now().date() - date.fromisoformat(sigv["last_bar"])).days
            sigv["stale"] = stale_days > 5                               # 실행기와 같은 기준(5일)보다 오래된 일봉이면 신호를 쓰지 않는다
        p["signal"] = sigv
        p["long_first_from"] = lf.isoformat() if lf else None
        # 정지(1주 > 예산): k2 의 qqqm_pro 계열만
        paused, budget_txt = False, None
        if lst is not None and hasattr(lst, "paused") and sigv:
            try:
                b = Decimal(str(params.get("pause_budget_krw", params.get("a_budget_krw", "450000"))))
                fx = Decimal(str(params.get("fx_krw_per_usd", "1400")))
                one = Decimal(str(sigv["price"])) * fx
                paused = int(b // one) < 1
                budget_txt = (f"{sig} 1주 ≈ ₩{one:,.0f} (환율 {fx:,.0f}) / 예산 ₩{b:,.0f} → "
                              + ("1주도 못 삼: 정지·홀딩" if paused else f"{int(b // one)}주 매수 가능"))
            except Exception:
                pass
        elif L and params.get("a_budget_krw") and sigv:
            try:
                b = Decimal(str(params["a_budget_krw"])); fx = Decimal(str(params.get("fx_krw_per_usd", "1400")))
                one = Decimal(str(sigv["price"])) * fx
                budget_txt = f"{L['symbol']} 1주 ≈ ₩{one:,.0f} / 예산 ₩{b:,.0f} → 약 {int(b // one)}주"
                if L["symbol"] != sig:
                    budget_txt = f"롱·숏 각각 예산 ₩{b:,.0f} 안 최대 주수 (환율 {fx:,.0f})"
            except Exception:
                pass
        p["paused"], p["budget_text"] = paused, budget_txt
        # 숏은 롱이 처음 산 뒤부터 (wait_for_long)
        wait = S and S["limits"].get("wait_for_long")
        long_started = True
        if wait:
            lr = by_sid.get(str(wait), [])
            reb = rebases.get(str(wait))
            long_started = any(it["state"] in SENT and it["side"] == "BUY" for it in lr) or bool(reb and int(reb["shares"]) > 0)
        p["wait_for_long"], p["long_started"] = bool(wait), long_started
        # 실행기의 마지막 실제 판정
        eng = (getattr(self, "engine_sig", {}) or {})
        e = eng.get(lid) or eng.get(shid)
        e_filter_side = None
        if (eng.get(lid) or {}).get("signal", "").endswith("_PRICE_FILTER_NO_BUY"):
            e, e_filter_side = eng[lid], "LONG"
        elif (eng.get(shid) or {}).get("signal", "").endswith("_PRICE_FILTER_NO_BUY"):
            e, e_filter_side = eng[shid], "SHORT"
        if e:
            nm = e["signal"]
            e = {**e, "state": ("PAUSED" if "_PAUSED" in nm else "WAIT" if nm.endswith("_WAIT_LONG_FIRST")
                                 else "LONG" if "_SIGNAL_BULL" in nm else "SHORT" if "_SIGNAL_BEAR" in nm else "NODATA"),
                 "long_first": nm.endswith("_LONG_FIRST") and "_SIGNAL_BULL" in nm}
            if (eng.get(shid) or {}).get("signal", "").endswith("_WAIT_LONG_FIRST"):
                e["state"] = "WAIT"
            if e_filter_side:
                e["state"], e["filtered"] = e_filter_side, True
        p["engine"] = e
        use_engine = bool(e) and (not sigv or sigv.get("stale"))
        old_series = (sigv or {}).get("series") if sigv and sigv.get("stale") else None
        old_until = sigv.get("last_bar") if old_series else None
        if use_engine:                                                   # 키움 일봉을 못 받으면 실행기 판정으로 표시
            ef, es = e.get("ema_fast"), e.get("ema_slow")
            sigv = {"ema_fast": ef, "ema_slow": es, "bull": e["state"] == "LONG",
                    "gap_pct": round((ef / es - 1) * 100, 2) if ef and es else None, "price": None, "live": False,
                    "last_bar": e["day"], "flip_price": None, "flip_dist_pct": None, "recent_flips": [], "series": [],
                    "bull_seen_since": None if not e["long_first"] else False, "engine": True}
            if old_series:                                               # 차트만은 저장 파일로 (기간을 표시)
                sigv["series"], sigv["series_until"] = old_series, old_until
            p["signal"], p["data_source"] = sigv, "실행기 기록"
        # 판정
        forced = bool(lf and sigv and sigv.get("bull_seen_since") is False)
        ls, ss = p["long_symbol"] or "-", p["short_symbol"] or "-"
        eday = e and f"{e['day'][4:6]}/{e['day'][6:]}{'경' if e.get('day_approx') else ''}"
        if use_engine:
            st_ = e["state"]
            state = st_
            text = {"LONG": f"롱 매수 중 — {ls} 매수 / {ss} 보유분 전량 매도" + (" (롱 우선 시작)" if e["long_first"] else ""),
                    "SHORT": f"숏 매수 중 — {ss} 매수 / {ls} 보유분 전량 매도",
                    "WAIT": f"하락 신호지만 롱({ls})이 아직 한 번도 사지 않아 숏({ss}) 매수 대기",
                    "PAUSED": f"정지·홀딩 — {sig} 1주가 예산 초과, 보유 {ls} 홀딩",
                    "NODATA": "실행기도 신호를 못 만듦"}[st_]
            if e.get("filtered"):
                text += " — 단, price_filter: 현재가가 EMA 빠른선 안쪽이라 그날 매수 없음 (전환 매도는 그대로)"
            text += f" · 실행기 마지막 판정 {eday} 장 마감 전 기준"
        elif not sigv:
            state, text = "NODATA", "신호 데이터 없음 (일봉 조회 실패 또는 부족)"
        elif sigv.get("stale"):
            state, text = "NODATA", f"신호 자료 없음 — 키움 일봉을 받지 못했고 실행기 판정 기록도 없음 (저장 파일은 {sigv['last_bar']}에 멈춤)"
        elif paused:
            state, text = "PAUSED", f"정지·홀딩 — 롱/숏 매수·매도 멈춤, 보유 {ls} 홀딩 (일목 전환선/구름 하단 이탈 시 전량 매도)"
        elif forced:
            state, text = "LONG", f"롱 우선 시작 — {p['long_first_from']} 이후 강세가 아직 없어 롱 고정: {ls} 매수, {ss} 보유분 전량 매도"
        elif sigv["bull"]:
            state, text = "LONG", f"상승 신호 — {ls} 매수 / {ss} 보유분 전량 매도"
        elif wait and not long_started:
            state, text = "WAIT", f"하락 신호지만 롱({ls})이 아직 한 번도 사지 않아 숏({ss}) 매수 대기"
        else:
            state, text = "SHORT", f"하락/중립 신호 — {ss} 매수 / {ls} 보유분 전량 매도"
        pf = params.get("price_filter") is True
        p["price_filter"] = pf
        p["filter_block"] = bool(use_engine and e and e.get("filtered"))
        if pf and not use_engine and sigv and not sigv.get("stale") and state in ("LONG", "SHORT") and sigv.get("price") is not None:
            px, efv = sigv["price"], sigv["ema_fast"]
            inside = (px <= efv) if state == "LONG" else (px >= efv)
            if inside:
                p["filter_block"] = True
                side_sym = ls if state == "LONG" else ss
                text += (f" — 단, price_filter: {sig} {'현재가' if sigv.get('live') else '종가'} ${px:,.2f} 가 EMA{ref.ema_fast} ${efv:,.2f} "
                         f"{'아래' if state == 'LONG' else '위'}라 오늘은 {side_sym} 매수 없음 (보유·전환 매도는 그대로). "
                         f"{sig} 가 ${efv:,.2f} {'보다 높아야' if state == 'LONG' else '보다 낮아야'} 다시 매수")
        p["state"], p["action_text"], p["forced_long"] = state, text, forced
        if e and not use_engine and e["state"] != state and not (state == "LONG" and e["state"] == "LONG"):
            p["engine_note"] = (f"참고: 실행기 마지막 판정({eday})은 {STATE_TXT.get(e['state'], e['state'])} — 그 뒤 종가로 신호가 바뀌었거나 "
                                f"자료 차이일 수 있어요. 실제 주문은 다음 마감 판정 때 실행기가 다시 정합니다")
        elif e and not use_engine:
            p["engine_note"] = f"실행기 마지막 판정({eday})도 {STATE_TXT.get(e['state'], e['state'])}"
        if sigv and not paused and not sigv.get("stale") and not sigv.get("engine"):
            fp = sigv["flip_price"]
            p["flip_text"] = (f"{sig} {'다음' if not sigv['live'] else '오늘'} 판정 종가가 ${fp:,.2f} "
                              + ("이하로 내려오면 숏으로 전환" if sigv["bull"] else ("보다 높으면 첫 강세 → 롱 우선 해제(이후 원래 신호)" if forced else "보다 높으면 롱으로 전환"))
                              + f" (현재 ${sigv['price']:,.2f}, {sigv['flip_dist_pct']:+.2f}%)")
        # 지금 실제로 사고 있는 쪽 (최근 매수 주문)
        last = []
        for sid in (lid, shid):
            for it in by_sid.get(sid, []):
                if it["side"] == "BUY" and it["state"] in SENT:
                    last.append(it)
        last.sort(key=lambda it: (it["trading_day"], it["created_utc"]))
        p["last_buy"] = None if not last else {**order_row(last[-1]), "strategy": last[-1]["strategy_id"]}
        p["legs"] = [{"role": "롱", "id": lid, "symbol": ls, "ledger": L and L["ledger"], "broker": L and L["broker"],
                      "enabled": L and L["enabled"]},
                     {"role": "숏", "id": shid, "symbol": ss, "ledger": S and S["ledger"], "broker": S and S["broker"],
                      "enabled": S and S["enabled"]}]
        p["params"] = {k: params.get(k) for k in ("ema_fast", "ema_slow", "tp_multiplier", "tp_enabled", "a_budget_krw",
                                                  "pause_budget_krw", "fx_krw_per_usd", "a_start_ny", "a_end_ny",
                                                  "a_ref_multiplier", "flip_sell_multiplier", "long_first", "long_first_from",
                                                  "min_qty", "budget_signal_shares") if k in params}
        return p

    def nq30(self):
        out = {"exists": NQ30_DIR.exists()}
        if not out["exists"]:
            return out
        stop = [n for n in ("STOP_NQ30", "STOP") if (NQ30_DIR / n).exists()] + (["~/stock_quant/STOP"] if (ROOT / "STOP").exists() else [])
        out["stop"] = stop
        out["arm"] = read_arm(NQ30_DIR / "nq30_arm.txt")
        out["rules"] = nq30_rules()
        try:
            cfg = json.loads((NQ30_DIR / "kiwoom_config.json").read_text())
            out["config"] = {k: cfg.get(k) for k in ("profile", "exec_mode", "max_new_b1_per_day", "max_order_notional_usd",
                                                    "reserve_usd", "loc_limit_pct", "sell_buffer")}
        except Exception:
            out["config"] = None
        try:
            st = json.loads((NQ30_DIR / "state.json").read_text())
            out["positions"] = [{"symbol": k, **{kk: v.get(kk) for kk in ("shares", "avg_cost", "buy_stage", "sell_stage", "last_date")}}
                                for k, v in st.items() if isinstance(v, dict) and (v.get("shares") or v.get("buy_stage"))]
            out["tracked"] = len(st)
            out["state_mtime"] = datetime.fromtimestamp((NQ30_DIR / "state.json").stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except Exception as exc:
            out["positions"], out["error"] = [], str(exc)
        return out

    def pnl(self, acct, month=None):
        """계좌의 전략별 일별 손익 (한 달). month = 'YYYY-MM' (없으면 이번 달)."""
        path = next((Path(p) for k, _, p in ACCOUNTS if k == acct), None)
        if not path:
            return {"error": "계좌 없음"}
        month = month or ny_now().strftime("%Y-%m")
        ck = (acct, month)
        hit = self.detail_cache.get(("pnl",) + ck)
        if hit and time.time() - hit[0] < CANDLE_CACHE_SEC:
            return hit[1]
        cfg = json.loads(path.read_text())
        gl = cfg.get("global", {})
        br = self.broker(gl.get("profile", "quant_bin"))
        jn = read_journal(gl.get("journal_path", ""))
        by_sid, reb_by = {}, {}
        for it in jn["intents"]:
            by_sid.setdefault(it["strategy_id"], []).append(it)
        for r in jn.get("all_rebases", []):
            reb_by.setdefault(r["strategy_id"], []).append(r)
        today_key = ny_now().strftime("%Y%m%d")
        mkey = month.replace("-", "")
        groups, missing, price_cache, months = {}, [], {}, set()
        objs_all = {}
        for sid0, sc0 in cfg.get("strategies", {}).items():
            if by_sid.get(sid0) or reb_by.get(sid0):
                try:
                    objs_all[sid0] = load_strategy(sid0, sc0)
                except Exception:
                    pass
        try:
            rz = daily_pnl(objs_all, by_sid, jn.get("all_rebases", []), days=100000)
        except Exception:
            rz = {"days": [], "total_realized": None, "since": None}
        r_month = sum((Decimal(str(x["pnl"] or 0)) for x in rz["days"] if x["day"].startswith(mkey)), Decimal(0))
        r_month_n = sum(x["ns"] for x in rz["days"] if x["day"].startswith(mkey))
        for sid, sc in cfg.get("strategies", {}).items():
            if not by_sid.get(sid) and not reb_by.get(sid) and not int((sc.get("initial_position") or {}).get("shares", 0) or 0):
                continue
            try:
                st = load_strategy(sid, sc)
            except Exception:
                continue
            kind = kind_of(sid, sc, st)
            sym = str(sc.get("symbol", "")).upper()
            if sym not in price_cache:
                rows, src = br.candles(sym, sc.get("exchange", "NASDAQ"), pages=3, prefer_yahoo=True)
                fresh = src.startswith("키움") or src.startswith("야후")
                price_cache[sym] = (_closes_map(rows) if (rows and fresh) else {}, src)
            closes, src = price_cache[sym]
            if not closes:
                missing.append(sym)
                continue
            daily, first = strategy_daily_pnl(st, by_sid.get(sid, []), reb_by.get(sid, []), closes, today_key)
            if not sc.get("enabled"):
                # 꺼진 전략은 마지막 주문(또는 장부 조정)일까지만 센다. 보유분이 다른 전략으로 넘어간 경우(예: tqqq -> tqqq_qld) 이중 계산을 막기 위함
                last = max([it["trading_day"] for it in by_sid.get(sid, [])] + [r["trading_day"] for r in reb_by.get(sid, [])] or ["0"])
                daily = {d: v for d, v in daily.items() if d <= last}
            for d in daily:
                months.add(d[:4] + "-" + d[4:6])
            if kind == "longshort":
                gk = "pair:" + st.signal_symbol
                pair_ids = [k for k, v in cfg["strategies"].items() if str(v.get("module", k)).split(".")[-1].endswith("_pro")
                            and str((v.get("params") or {}).get("signal_symbol", "")).upper() == st.signal_symbol]
                syms = sorted({str(cfg["strategies"][k].get("symbol", "")).upper() for k in pair_ids},
                              key=lambda x: 0 if x == st.signal_symbol or x == sym and st.long_side else 1)
                label = " ⇄ ".join(syms) if len(syms) > 1 else sym
                sel = f"pair:{next((k for k in pair_ids if getattr(load_strategy(k, cfg['strategies'][k]), 'long_side', False)), sid)}:"                       f"{next((k for k in pair_ids if not getattr(load_strategy(k, cfg['strategies'][k]), 'long_side', True)), '')}"
            elif kind == "nq60":
                gk, label, sel = "nq60", "NQ60 그룹", "group:nq60"
            else:
                gk, label, sel = sid, f"{sym} · {sid}", sid
            g = groups.setdefault(gk, {"key": gk, "label": label, "sel": sel, "enabled": False, "days": {}, "ids": []})
            g["enabled"] = g["enabled"] or bool(sc.get("enabled"))
            g["ids"].append(sid)
            for d, v in daily.items():
                if d.startswith(mkey):
                    g["days"][d] = g["days"].get(d, Decimal(0)) + v
        # 이번 달 거래일 (종가가 있는 날)
        all_days = sorted({d for sym, (cl, _) in price_cache.items() for d in cl if d.startswith(mkey) and d < today_key})
        rows_out = []
        for g in groups.values():
            tot = sum(g["days"].values(), Decimal(0))
            if not g["days"]:
                continue
            rows_out.append({"key": g["key"], "label": g["label"], "sel": g["sel"], "enabled": g["enabled"], "ids": g["ids"],
                             "total": f(tot), "days": {d: f(v) for d, v in g["days"].items()}})
        rows_out.sort(key=lambda r: -(r["total"] or 0))
        day_tot = {d: (f(sum((Decimal(str(r["days"].get(d) or 0)) for r in rows_out), Decimal(0)))
                       if any(d in r["days"] for r in rows_out) else None) for d in all_days}
        ms = sorted(months | {ny_now().strftime("%Y-%m")})
        out = {"acct": acct, "month": month, "days": all_days, "rows": rows_out, "day_totals": day_tot,
               "total": f(sum((Decimal(str(r["total"] or 0)) for r in rows_out), Decimal(0))),
               "missing_price": sorted(set(missing)), "months": ms,
               "realized_total": f(sum((Decimal(str(x["pnl"] or 0)) for x in rz["days"]), Decimal(0))), "realized_since": rz["since"],
               "realized_month": f(r_month), "realized_month_sells": r_month_n,
               "prev": max([m for m in ms if m < month], default=None), "next": min([m for m in ms if m > month], default=None),
               "errors": []}
        self.detail_cache[("pnl",) + ck] = (time.time(), out)
        return out

    def invalidate(self):
        with self.lock:
            self.data, self.at = None, 0

    def detail(self, acct, sid):
        """전략 하나의 추세 지표 (클릭할 때만 조회)."""
        key = (acct, sid)
        hit = self.detail_cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SEC:
            return hit[1]
        data = self.get()
        a = next((x for x in data["accounts"] if x["key"] == acct), None)
        s = next((x for x in (a or {}).get("strategies", []) if x["id"] == sid), None)
        if not s:
            return {"error": "전략 없음"}
        prof = next((json.loads(Path(p).read_text()).get("global", {}).get("profile") for k, _, p in ACCOUNTS if k == acct), "quant_bin")
        rows, src = self.broker(prof).candles(s["symbol"], s["exchange"], pages=5)
        out = {"trend": trend_info(rows) if rows else None, "data_source": src}
        self.detail_cache[key] = (time.time(), out)
        return out


# ----------------------------------------------------------------------------- 백테스트 결과 (qt.bt.bt_dashboard 가 만든 파일, 읽기만)
BT_FILE = ROOT / "bt_dashboard_results" / "bt_dashboard.json"
_bt_cache = {"mtime": None, "data": None}


def bt_result(acct, sel):
    """sel: 전략id | pair:롱:숏 | group:nq60"""
    try:
        mt = BT_FILE.stat().st_mtime
    except OSError:
        return {"missing": True, "file": str(BT_FILE)}
    if _bt_cache["mtime"] != mt:
        _bt_cache["data"], _bt_cache["mtime"] = json.loads(BT_FILE.read_text()), mt
    d = _bt_cache["data"]
    base = {"generated_kst": d.get("generated_kst"), "assumptions": d.get("assumptions", []), "periods_order": d.get("periods", [])}
    if sel.startswith("pair:"):
        _, lid, shid = sel.split(":", 2)
        pr = (d.get("pairs", {}).get(acct, {}) or {}).get(f"{lid}:{shid or 'None'}") \
            or (d.get("pairs", {}).get(acct, {}) or {}).get(f"{lid}:{shid}")
        legs = {k: (d.get("accounts", {}).get(acct, {}) or {}).get(k) for k in (lid, shid) if k}
        if not pr:
            return {**base, "none": True}
        data = {}
        for k in (pr.get("long"), pr.get("short")):
            if k and legs.get(k) and legs[k].get("symbol"):
                data[legs[k]["symbol"]] = d.get("data", {}).get(legs[k]["symbol"])
        return {**base, "kind": "pair", "periods": pr.get("periods", {}),
                "legs": {k: {"symbol": (v or {}).get("symbol"), "error": (v or {}).get("error"),
                             "periods": {pk: {x: pv.get(x) for x in ("pnl", "ret_pct", "peak_cost", "counts", "first_buy", "error")}
                                         for pk, pv in ((v or {}).get("periods") or {}).items()}} for k, v in legs.items()},
                "data": data}
    if sel.startswith("group:"):
        g = (d.get("groups", {}).get(acct, {}) or {}).get(sel.split(":", 1)[1])
        return {**base, "kind": "group", "periods": (g or {}).get("periods", {})} if g else {**base, "none": True}
    r = (d.get("accounts", {}).get(acct, {}) or {}).get(sel)
    if not r:
        return {**base, "none": True}
    return {**base, "kind": "single", "error": r.get("error"), "periods": r.get("periods", {}),
            "data": {r.get("symbol"): d.get("data", {}).get(r.get("symbol"))} if r.get("symbol") else {}}


# ----------------------------------------------------------------------------- 웹 서버
def make_handler(col, allowed_hosts=None):
    page = Path(__file__).with_name("dashboard.html")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _host_ok(self):
            """주소창 이름이 127.0.0.1/localhost 일 때만 응답 (악성 사이트가 DNS 를 바꿔 이 화면을 읽는 'DNS rebinding' 차단)."""
            if allowed_hosts is None:
                return True
            h = (self.headers.get("Host") or "").strip().lower()
            return h in allowed_hosts

        def _send(self, code, body, ctype):
            b = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "forbidden host", "text/plain")
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, page.read_text(encoding="utf-8"), "text/html; charset=utf-8")
                if u.path == "/api/data":
                    return self._send(200, json.dumps(col.get(refresh=q.get("refresh") == ["1"]), ensure_ascii=False, default=str),
                                      "application/json; charset=utf-8")
                if u.path == "/api/bt":
                    return self._send(200, json.dumps(bt_result(q.get("acct", [""])[0], q.get("id", [""])[0]),
                                                      ensure_ascii=False, default=str), "application/json; charset=utf-8")
                if u.path == "/api/pnl":
                    return self._send(200, json.dumps(col.pnl(q.get("acct", [""])[0], (q.get("month") or [None])[0]),
                                                      ensure_ascii=False, default=str), "application/json; charset=utf-8")
                if u.path == "/api/detail":
                    return self._send(200, json.dumps(col.detail(q.get("acct", [""])[0], q.get("id", [""])[0]),
                                                      ensure_ascii=False, default=str), "application/json; charset=utf-8")
                return self._send(404, "not found", "text/plain")
            except Exception as exc:
                return self._send(500, json.dumps({"error": f"{type(exc).__name__}: {exc}"}), "application/json")

    return H


# ----------------------------------------------------------------------------- 코드가 바뀌면 스스로 다시 시작
def _code_stamp():
    """qt/ 아래 대시보드가 쓰는 .py 파일들의 가장 최근 수정 시각 (백테스트·테스트 폴더 제외)."""
    m = 0.0
    for f in Path(__file__).resolve().parent.rglob("*.py"):
        if {"bt", "tests", "__pycache__"} & set(f.parts):
            continue
        try:
            m = max(m, f.stat().st_mtime)
        except OSError:
            pass
    return m


def _watch_code(argv):
    """git pull 로 코드가 바뀌면 (파일이 15초 이상 더 안 바뀐 뒤) 새 코드를 시험 삼아 불러 보고, 문제없으면 같은 옵션으로 다시 시작.
    새 코드에 오류가 있으면 재시작하지 않고 지금 것을 계속 쓴다 (dashboard.log 에 기록)."""
    import os
    import subprocess
    import sys
    base = _code_stamp()
    seen, t_seen = base, time.time()
    while True:
        time.sleep(20)
        now = _code_stamp()
        if now == base:
            continue
        if now != seen:
            seen, t_seen = now, time.time()
            continue
        if time.time() - t_seen < 15:
            continue
        root = Path(__file__).resolve().parent.parent
        r = subprocess.run([sys.executable, "-c", "import qt.dashboard"], cwd=str(root), capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            print(f"[{datetime.now():%m-%d %H:%M}] 새 코드를 불러오지 못해 재시작 보류 (지금 것 계속 사용): {(r.stderr or '').strip()[-300:]}", flush=True)
            base = now
            continue
        print(f"[{datetime.now():%m-%d %H:%M}] 코드가 바뀌어 대시보드를 다시 시작합니다", flush=True)
        os.chdir(str(root))
        os.execv(sys.executable, [sys.executable, "-m", "qt.dashboard"] + list(argv))


def main(argv=None):
    ap = argparse.ArgumentParser(description="전략 대시보드 (읽기 전용)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-broker", action="store_true", help="키움 조회 없이 설정·장부·저장된 일봉만")
    ap.add_argument("--dump", metavar="FILE", help="웹 서버 대신 데이터를 JSON 파일로 저장하고 종료 (점검용)")
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    a = ap.parse_args(argv)
    col = Collector(use_broker=not a.no_broker)
    if a.dump:
        Path(a.dump).write_text(json.dumps(col.get(), ensure_ascii=False, default=str, indent=1))
        print("저장:", a.dump)
        return
    allowed = None
    if a.host in ("127.0.0.1", "localhost", "::1"):
        allowed = {f"127.0.0.1:{a.port}", f"localhost:{a.port}", f"[::1]:{a.port}"}
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(col, allowed))
    threading.Thread(target=_watch_code, args=(argv,), daemon=True).start()
    print(f"대시보드: http://{'127.0.0.1' if a.host == '0.0.0.0' else a.host}:{a.port}  (끄기: Ctrl+C) — 첫 화면은 키움 조회로 수십 초 걸릴 수 있음")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
