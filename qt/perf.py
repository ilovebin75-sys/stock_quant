#!/usr/bin/env python3
"""계좌별 성과 기록 + 기간별 리포트 (읽기 전용 조회만, 주문 없음, 주문 저널을 건드리지 않음).

  python -m qt.perf record                      두 계좌(bin, k2)의 장 마감 성과를 기록
  python -m qt.perf record --account k2         한 계좌만
  python -m qt.perf report                      일별 리포트 (두 계좌)
  python -m qt.perf report --period week        주별  (day | week | month | year)
  python -m qt.perf report --period month --account bin --from 2026-01-01 --csv ~/perf_bin_month.csv
  python -m qt.perf show                        저장된 일별 원자료
  python -m qt.perf orders --account bin --from 20261210 [--symbol TQQQ]   키움 주문내역 원본 행 확인 (진단용)
자동 기록: bash ~/stock_quant/qt/setup_perf.sh (한국시간 화~토 06:20) / 해제: bash ~/stock_quant/qt/stop_perf.sh

저장 위치: ~/stock_quant/qt_state/perf.sqlite3 (계좌 구분 열 account, 주문 저널과 별도 파일)
  snapshots     하루 1행: 평가금액, 매입금액, 평가이익(USD/원), 주문가능 USD, 그날 실현손익,
                원본 잔고 JSON, 그 시점 주문내역의 주문별 누적 체결수량/단가(raw_orders)
  trades_daily  기록일별 매수금액/매도금액/실현손익 (직전 기록 이후 새로 체결된 수량 기준)

계산 기준 (USD, 해외주식)
- 평가금액   = 키움 잔고 행 evlt_amt 합, 매입금액 = frgn_stk_book_amt 합, 평가이익 = pl_amt 합 (키움 기준)
- 실현손익   = (매도 체결단가 - 그 시점 이동평균 단가) x 매도수량. 수수료/세금 미반영.
               출발점 = 직전 기록의 키움 잔고(보유수량 poss_qty, 평균단가 frgn_stk_book_uv), 매 기록마다 키움 잔고로 다시 맞춘다.
               체결 = 주문별 누적 체결수량(cntr_qty)이 직전 기록 때보다 늘어난 만큼만 (부분체결은 늘어난 수량, 단가는 누적 체결금액 차이).
               주문 날짜·시각(한국/뉴욕 날짜)을 해석하지 않으므로 날짜 경계나 '직전 기록 전에 내고 뒤에 체결된 주문'에 영향받지 않는다.
               직전 잔고 + 새 체결로 계산한 수량이 지금 키움 잔고와 다르면(잔고 행이 없으면 0주) 그 종목에 경고.
               주문내역 조회 기간 = 기준일 3일 전(한국 날짜)부터 지금 한국 날짜까지.
- 기간 손익  = 기간 실현손익 + (기간 말 평가이익 - 직전 기록일 평가이익). 입출금·신규 매수 원금은 손익에 들어가지 않는다.
- 일 수익률  = 그날 손익 / (직전 기록일 평가금액 + 그날까지의 매수금액)
- 기간 수익률 = 일 수익률을 이어 곱한 시간가중수익률 (입출금/매수 규모 변화의 영향을 줄임)
- 평가이익률 = 기간 말 평가이익 / 기간 말 매입금액
- 첫 기록일은 비교할 직전 값이 없어 손익을 계산하지 않는다(기준일). 기록이 빠진 날은 다음 기록일 손익에 합쳐진다.
"""
import argparse
import csv
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .core.common import CENT, NY

ROOT = Path.home() / "stock_quant"
DB = "~/stock_quant/qt_state/perf.sqlite3"
ACCOUNTS = {"bin": str(ROOT / "qt_config.json"), "k2": str(ROOT / "qt_config_k2.json")}
Z = Decimal("0")

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
  account TEXT NOT NULL, day TEXT NOT NULL, recorded_utc TEXT NOT NULL, profile TEXT,
  eval_usd TEXT, book_usd TEXT, unrealized_usd TEXT,
  eval_krw TEXT, book_krw TEXT, unrealized_krw TEXT, fx_krw_per_usd TEXT,
  cash_usd TEXT, realized_usd TEXT, n_holdings INTEGER,
  warnings TEXT, raw_balance TEXT, raw_cash TEXT, raw_orders TEXT,
  PRIMARY KEY (account, day));
CREATE TABLE IF NOT EXISTS trades_daily (
  account TEXT NOT NULL, day TEXT NOT NULL,
  buy_usd TEXT, sell_usd TEXT, sell_cost_usd TEXT, realized_usd TEXT, n_buys INTEGER, n_sells INTEGER,
  updated_utc TEXT NOT NULL,
  PRIMARY KEY (account, day));
"""


# ---------- 저장소 ----------
def connect(path=DB):
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(snapshots)")}
    if "raw_orders" not in cols:                                   # 예전 파일에 열 추가 (기존 행은 NULL)
        con.execute("ALTER TABLE snapshots ADD COLUMN raw_orders TEXT")
    return con


def _s(x):
    return None if x is None else str(x)


def _d(v):
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).replace(",", "").strip().lstrip("+"))
    except Exception:
        return None


def save_snapshot(con, snap):
    cols = ["account", "day", "recorded_utc", "profile", "eval_usd", "book_usd", "unrealized_usd", "eval_krw", "book_krw",
            "unrealized_krw", "fx_krw_per_usd", "cash_usd", "realized_usd", "n_holdings", "warnings", "raw_balance", "raw_cash",
            "raw_orders"]
    vals = [snap.get(c) if c in ("n_holdings",) else _s(snap.get(c)) for c in cols]
    with con:
        con.execute(f"INSERT OR REPLACE INTO snapshots ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)


def save_trades(con, account, days, after=None, upto=None):
    """(after, upto] 구간의 일별 체결 집계를 지우고 days 로 바꾼다."""
    now = datetime.now(timezone.utc).isoformat()
    with con:
        if upto:
            con.execute("DELETE FROM trades_daily WHERE account=? AND day>? AND day<=?", (account, after or "", upto))
        for day, t in days.items():
            con.execute("INSERT OR REPLACE INTO trades_daily VALUES (?,?,?,?,?,?,?,?,?)",
                        (account, day, _s(t["buy"]), _s(t["sell"]), _s(t["cost"]), _s(t["pnl"]), t["nb"], t["ns"], now))


def load(con, account):
    snaps = [dict(r) for r in con.execute("SELECT * FROM snapshots WHERE account=? ORDER BY day", (account,))]
    trades = {r["day"]: dict(r) for r in con.execute("SELECT * FROM trades_daily WHERE account=? ORDER BY day", (account,))}
    return snaps, trades


def accounts_in(con):
    return [r[0] for r in con.execute("SELECT DISTINCT account FROM snapshots ORDER BY account")]


# ---------- 수집 (읽기 전용) ----------
def summarize_balance(rows, cash_rows=()):
    """키움 잔고 행 -> 계좌 합계. USD 가 아닌 통화의 종목은 합계에서 빼고 경고."""
    tot = {k: Z for k in ("eval_usd", "book_usd", "unrealized_usd", "eval_krw", "book_krw")}
    n, warns, fx = 0, [], None
    for r in rows:
        if not isinstance(r, dict) or not str(r.get("stk_cd", "")).strip():
            continue
        cur = str(r.get("crnc_code") or "USD").strip() or "USD"
        sym = str(r["stk_cd"]).strip().upper()
        if cur != "USD":
            warns.append(f"{sym}: 통화 {cur} - 합계에서 제외")
            continue
        ev, bk, pl = _d(r.get("evlt_amt")), _d(r.get("frgn_stk_book_amt")), _d(r.get("pl_amt"))
        if ev is None:
            warns.append(f"{sym}: 평가금액 없음 - 합계에서 제외")
            continue
        n += 1
        tot["eval_usd"] += ev
        tot["book_usd"] += bk if bk is not None else Z
        tot["unrealized_usd"] += pl if pl is not None else (ev - (bk or Z))
        tot["eval_krw"] += _d(r.get("evlt_amt_krw")) or Z
        tot["book_krw"] += _d(r.get("frgn_stk_book_amt_krw")) or Z
        fx = fx or _d(r.get("exch_rate"))
    tot["unrealized_krw"] = tot["eval_krw"] - tot["book_krw"]
    usd = [x for x in cash_rows if isinstance(x, dict) and x.get("crnc_code") == "USD"]
    cash = _d(usd[0].get("fc_ord_alowa")) if len(usd) == 1 else None
    return dict(tot, n_holdings=n, fx_krw_per_usd=fx, cash_usd=cash), warns


def replay_covered(fills, init_shares, init_avg):
    """이동평균 재계산. 알려진 보유분을 넘는 매도 수량은 매입원가를 몰라 실현손익에서 뺀다 (원가 0 으로 계산하면 매도금액 전체가 이익이 됨).
    (fills, 최종 수량, 보유 초과 매도 수량)"""
    shares, cost, over = int(init_shares), Decimal(init_avg) * int(init_shares), 0
    for f in fills:
        if f["side"] == "BUY":
            shares += f["qty"]; cost += f["price"] * f["qty"]
        else:
            avg = cost / shares if shares else Z
            covered = min(f["qty"], shares)
            over += f["qty"] - covered
            f["cost"], f["pnl"] = avg * covered, (f["price"] - avg) * covered
            shares -= covered; cost = avg * shares
    return fills, shares, over


def qty_warning(sym, computed, broker, over):
    """수량 점검 경고 문구 (없으면 None). 계산 수량 = 기준 보유분 + 기준 시각 이후 체결, 키움 잔고 행이 없으면 0주."""
    if computed != broker:
        msg = f"{sym}: 수량 불일치 - 계산 {computed}주 / 키움 잔고 {broker}주 (차이 {computed - broker:+d}주)"
        if over:
            msg += f", 기준 보유분보다 {over}주 더 매도된 체결 있음(그 수량은 실현손익에서 제외)"
        return msg + " - 주문내역에 없는 입고·출고·분할 또는 조회 누락 가능, 이 종목 실현손익이 부정확할 수 있음"
    if over:
        return (f"{sym}: 수량은 키움과 같음({broker}주). 다만 기준 보유분보다 {over}주 더 매도된 체결이 있어 "
                f"그 {over}주는 매입단가를 몰라 실현손익에서 제외함")
    return None


def trades_by_day(fills, base_positions=None, balance=None):
    """키움 체결 목록 -> {뉴욕거래일: 매수/매도/실현손익} (종목별 이동평균). 경고 목록도 돌려준다.
    balance 를 주면 체결이 없는 종목도 기준 보유분과 키움 잔고 수량을 비교한다."""
    base, out, warns = base_positions or {}, {}, []
    syms = {f["symbol"] for f in fills} | set(base) | (set(balance) if balance is not None else set())
    for sym in sorted(syms):
        fs = sorted((f for f in fills if f["symbol"] == sym), key=lambda f: f["t"])
        if fs and fs[0]["cur"] != "USD":
            warns.append(f"{sym}: 통화 {fs[0]['cur']} - 실현손익 합계에서 제외")
            continue
        bp = base.get(sym, {})
        fs, shares, over = replay_covered(fs, int(bp.get("shares", 0)), _d(bp.get("avg_cost", 0)) or Z)
        if balance is not None and (fs or sym in base or balance.get(sym, 0)):
            w = qty_warning(sym, shares, balance.get(sym, 0), over)      # 잔고 행이 없으면 전량 매도 = 0주
            if w:
                warns.append(w)
        elif over:
            warns.append(qty_warning(sym, shares, shares, over))
        for f in fs:
            d = out.setdefault(f["day"], {"buy": Z, "sell": Z, "cost": Z, "pnl": Z, "nb": 0, "ns": 0})
            amt = f["price"] * f["qty"]
            if f["side"] == "BUY":
                d["buy"] += amt; d["nb"] += 1
            else:
                d["sell"] += amt; d["ns"] += 1; d["cost"] += f.get("cost", Z); d["pnl"] += f.get("pnl", Z)
    return out, warns


def positions_from_balance(rows):
    """키움 잔고 행 -> {티커: {"shares", "avg_cost"}} (USD, 보유 1주 이상). 평균단가 = frgn_stk_book_uv, 없으면 매입금액/수량."""
    out = {}
    for r in rows or []:
        if not isinstance(r, dict) or not str(r.get("stk_cd", "")).strip():
            continue
        if (str(r.get("crnc_code") or "USD").strip() or "USD") != "USD":
            continue
        q = int(_d(r.get("poss_qty")) or 0)
        if q <= 0:
            continue
        avg = _d(r.get("frgn_stk_book_uv"))
        if not avg:
            bk = _d(r.get("frgn_stk_book_amt"))
            avg = (bk / q) if bk else Z
        out[str(r["stk_cd"]).strip().upper()] = {"shares": q, "avg_cost": avg}
    return out


def balance_qty(rows):
    """{티커: 보유수량(poss_qty)}. 전량 매도한 종목은 키움이 행을 주지 않으므로 없으면 0주로 본다."""
    return {str(r["stk_cd"]).strip().upper(): int(_d(r.get("poss_qty")) or 0) for r in rows or []
            if isinstance(r, dict) and str(r.get("stk_cd", "")).strip()}


def prev_snapshot(con, account, day):
    """day 보다 앞선 가장 최근 기록 (dict) 또는 None (이번 기록이 기준일)."""
    r = con.execute("SELECT * FROM snapshots WHERE account=? AND day<? ORDER BY day DESC LIMIT 1", (account, day)).fetchone()
    return dict(r) if r else None


KST = timezone(timedelta(hours=9))


def _key(r):
    return "|".join((str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip(), str(r.get("stk_cd", "")).strip().upper()))


def order_state(hist):
    """키움 주문내역 -> {주문키: [체결수량, 체결평균단가]} (그 시점까지의 누적 체결). 주문키 = 주문일|주문번호|종목."""
    out = {}
    for r in hist:
        if not isinstance(r, dict) or not str(r.get("ord_no", "")).strip():
            continue
        out[_key(r)] = [int(_d(r.get("cntr_qty")) or 0), str(_d(r.get("cntr_uv")) or Z)]
    return out


def new_fills(hist, prev_seen, auto_nos=()):
    """직전 기록 이후 새로 체결된 수량만 체결로 만든다 (주문 시각·날짜 해석에 기대지 않음).
    직전 기록 때 이미 체결돼 있던 수량은 직전 잔고에 반영돼 있으므로 뺀다. 부분체결이 이어진 주문은 늘어난 수량만,
    단가는 누적 체결금액의 차이로 계산. (fills, 경고)"""
    out, warns, seen = [], [], set()
    for r in hist:
        if not isinstance(r, dict):
            continue
        k = _key(r)
        side = {"매수": "BUY", "매도": "SELL"}.get(str(r.get("slby_tp_nm", "")).strip())
        if k in seen or side is None or not str(r.get("ord_no", "")).strip():
            continue
        seen.add(k)
        q, uv = int(_d(r.get("cntr_qty")) or 0), _d(r.get("cntr_uv")) or Z
        q0, uv0 = prev_seen.get(k, [0, "0"])
        q0, uv0 = int(q0), _d(uv0) or Z
        dq = q - q0
        if dq < 0:
            warns.append(f"{k}: 체결수량이 직전 기록보다 줄어듦({q0}->{q}) - 무시")
            continue
        if dq == 0 or uv <= 0:
            continue
        px = (q * uv - q0 * uv0) / dq if q0 else uv
        if px <= 0:
            px = uv
        no = str(r.get("ord_no", "")).strip()
        out.append({"side": side, "qty": dq, "price": px, "symbol": str(r.get("stk_cd", "")).strip().upper(),
                    "name": str(r.get("stk_nm", "")).strip(), "cur": str(r.get("crnc_code", "") or "USD").strip() or "USD",
                    "how": "자동" if no in auto_nos else "수동", "no": no, "partial_from": q0,
                    "t": f"{str(r.get('ord_dt', '')).strip()} {str(r.get('ord_time', '')).strip()} {no}"})
    out.sort(key=lambda f: f["t"])
    return out, warns


def record_day(now_ny, sessions=None):
    """기록할 뉴욕 거래일 'YYYYMMDD'. 장 마감(16:00 NY, 조기폐장 반영) 이후에만 그날, 그 전이면 None (장중 값 저장 방지).
    주말/휴일에는 직전 거래일."""
    d = now_ny.date()
    if sessions is not None:
        try:
            cal = sessions.cal
            if cal.is_session(d.isoformat()):
                close = cal.session_close(d.isoformat()).to_pydatetime().astimezone(NY)
                return d.strftime("%Y%m%d") if now_ny >= close else None
            return cal.date_to_session(d.isoformat(), direction="previous").strftime("%Y%m%d")
        except Exception:
            pass
    if d.weekday() < 5:                                         # 달력이 없으면 평일 16:00 기준 (휴일은 구분 못 함)
        return d.strftime("%Y%m%d") if now_ny.hour >= 16 else None
    return (d - timedelta(days=d.weekday() - 4)).strftime("%Y%m%d")


def auto_order_nos(db):
    """주문 저널의 주문번호 (자동/수동 구분용). 읽기 전용 연결로만 열고 없거나 실패하면 빈 집합."""
    p = Path(db).expanduser()
    if not p.is_file():
        return set()
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            return {str(r[0]).strip() for r in con.execute("SELECT broker_order_no FROM intents") if r[0]}
        finally:
            con.close()
    except sqlite3.Error:
        return set()


def resolve_day(now_ny=None):
    now_ny = now_ny or datetime.now(NY)
    try:
        from .core.broker import XnysSession
        sess = XnysSession()
    except Exception:
        sess = None
    day = record_day(now_ny, sess)
    if day is None:
        raise RuntimeError("장 마감 전입니다 (뉴욕 16:00 이후 기록). 강제로 기록하려면 --day YYYYMMDD")
    return day


def collect(config_path, account, now_ny=None, io=None, day=None, prev=None):
    """한 계좌의 기록을 만든다 (조회만). io 는 테스트용 주입. prev = 직전 기록(prev_snapshot) 또는 None.
    - 매 기록마다 잔고와 함께 주문내역(누적 체결수량)을 저장한다.
    - 실현손익 = 직전 기록의 키움 잔고(수량·평균단가)에서 출발해, 직전 기록 이후 '새로 늘어난 체결수량'만 이동평균으로 계산.
      주문 날짜·시각을 해석하지 않으므로 한국/뉴욕 날짜 경계, 직전 기록 전에 내고 뒤에 체결된 주문, 부분체결에 영향받지 않는다.
    - prev 가 None 이면 기준일: 실현손익 없음(trades=None)."""
    from . import weekly_report as wr
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl = cfg.get("global", {})
    profile = gl.get("profile", "quant_bin")
    day = day or resolve_day(now_ny)
    now_utc = (now_ny or datetime.now(NY)).astimezone(timezone.utc)
    if io is None:
        from .core.broker import KiwoomIO
        io = KiwoomIO(profile)
    bal_rows = [r for r in io._cli("accounts", "balance").get("result_list", []) if isinstance(r, dict)]
    cash_rows = [r for r in io._cli("accounts", "cash").get("result_list", []) if isinstance(r, dict)]
    tot, warns = summarize_balance(bal_rows, cash_rows)
    prev_orders = None
    if prev is not None and prev.get("raw_orders"):
        try:
            prev_orders = json.loads(prev["raw_orders"])
        except ValueError:
            prev_orders = None
    # 조회 기간(한국 날짜): 직전 기록과 같은 시작일 ~ 지금 한국 날짜. 기준일은 3일 전부터(그 전 주문은 이미 끝난 주문).
    q_end = now_utc.astimezone(KST).strftime("%Y%m%d")
    q_start = (prev_orders or {}).get("q_start") or (now_utc.astimezone(KST).date() - timedelta(days=3)).strftime("%Y%m%d")
    trades, realized, raw_orders = None, None, None
    try:
        try:
            hist = wr.account_orders(io, q_start, q_end)
        except Exception as exc:
            from .core.broker import is_confirmed_empty_history
            if not is_confirmed_empty_history(exc):
                raise
            hist = []                                            # 기간 안에 주문이 하나도 없음
        raw_orders = json.dumps({"q_start": q_start, "q_end": q_end, "seen": order_state(hist)}, ensure_ascii=False)
        if prev is None:
            warns.append("첫 기록일(기준일): 지금 키움 잔고와 주문 체결 상태를 기준으로 저장, 실현손익은 다음 기록일부터 계산")
        elif prev_orders is None:
            warns.append(f"직전 기록({prev['day']})에 주문 체결 상태가 없어(예전 방식 기록 또는 그때 주문내역 조회 실패) 실현손익을 계산할 수 없음 - "
                         f"이번 기록이 다음 기록의 기준이 됩니다")
        else:
            db = gl.get("journal_path")
            fills, fw = new_fills(hist, prev_orders.get("seen", {}), auto_order_nos(db) if db else set())
            warns += fw
            fills = [dict(f, day=day) for f in fills]           # 직전 기록 이후 체결은 이번 기록일 손익
            prev_rows = json.loads(prev.get("raw_balance") or "[]")
            trades, tw = trades_by_day(fills, positions_from_balance(prev_rows), balance_qty(bal_rows))
            warns += tw
            trades = trades or {day: {"buy": Z, "sell": Z, "cost": Z, "pnl": Z, "nb": 0, "ns": 0}}
            realized = trades[day]["pnl"]
    except Exception as exc:
        warns.append(f"키움 주문내역 조회 실패({type(exc).__name__}: {exc}) - 실현손익 미기록")
    snap = dict(tot, account=account, day=day, profile=profile, realized_usd=realized,
                recorded_utc=now_utc.isoformat(), warnings="\n".join(warns) or None, raw_orders=raw_orders,
                raw_balance=json.dumps(bal_rows, ensure_ascii=False), raw_cash=json.dumps(cash_rows, ensure_ascii=False))
    return snap, trades


def cmd_record(a):
    con = connect(a.db)
    rc = 0
    for acct, path in targets(a):
        if not Path(path).expanduser().is_file():
            print(f"[{acct}] 설정 파일 없음: {path} - 건너뜀")
            continue
        try:
            day = a.day.replace("-", "") if a.day else None
            day = day or resolve_day()
            prev = prev_snapshot(con, acct, day)
            snap, trades = collect(path, acct, day=day, prev=prev)
            exists = con.execute("SELECT 1 FROM snapshots WHERE account=? AND day=?", (acct, snap["day"])).fetchone()
            if exists and not a.overwrite:
                print(f"[{acct}] {snap['day']} 이미 기록됨 - 건너뜀 (--overwrite 로 덮어쓰기)")
            else:
                save_snapshot(con, snap)
                print(f"[{acct}] {snap['day']} 기록: 평가금액 {money(snap['eval_usd'])} / 매입금액 {money(snap['book_usd'])} / "
                      f"평가이익 {sgn(snap['unrealized_usd'])} / 실현손익 {sgn(snap['realized_usd'])} / 보유 {snap['n_holdings']}종목")
            if trades is not None and (not exists or a.overwrite):
                save_trades(con, acct, trades, after=prev["day"], upto=day)
            for w in (snap["warnings"] or "").splitlines():
                print(f"[{acct}] ⚠ {w}")
        except Exception as exc:
            rc = 1
            print(f"[{acct}] 기록 실패: {type(exc).__name__}: {exc}")
    return rc


# ---------- 리포트 계산 ----------
def daily_rows(snaps, trades):
    """기록일마다 손익·수익률. 첫 기록일은 손익 None (기준일)."""
    out, prev = [], None
    for s in snaps:
        ev, bk, ur = _d(s["eval_usd"]) or Z, _d(s["book_usd"]) or Z, _d(s["unrealized_usd"]) or Z
        row = {"day": s["day"], "eval_usd": ev, "book_usd": bk, "unrealized_usd": ur, "eval_krw": _d(s["eval_krw"]),
               "cash_usd": _d(s["cash_usd"]), "realized_usd": None, "pnl_usd": None, "ret": None,
               "prev_day": prev["day"] if prev else None, "prev_eval_usd": prev["eval_usd"] if prev else None,
               "prev_unrealized_usd": prev["unrealized_usd"] if prev else None}
        if prev is not None:
            span = [t for d, t in trades.items() if prev["day"] < d <= s["day"]]
            if span or trades:
                rz = sum((_d(t["realized_usd"]) or Z for t in span), Z)
            else:                                                   # 체결 집계가 없으면 기록 당시 값
                rz = _d(s["realized_usd"]) or Z
            buys = sum((_d(t["buy_usd"]) or Z for t in span), Z)
            pnl = rz + ur - prev["unrealized_usd"]
            base = prev["eval_usd"] + buys
            row.update(realized_usd=rz, pnl_usd=pnl, ret=(pnl / base) if base > 0 else None)
        out.append(row)
        prev = row
    return out


def period_key(day, period):
    d = date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if period == "day":
        return d.isoformat()
    if period == "week":
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    if period == "month":
        return d.strftime("%Y-%m")
    return d.strftime("%Y")


def aggregate(rows, period, start=None, end=None):
    """일별 행 -> 기간별 (손익 합, 실현손익 합, 연결 수익률, 기간 말 평가금액/평가이익)."""
    groups = {}
    for r in rows:
        if (start and r["day"] < start) or (end and r["day"] > end):
            continue
        groups.setdefault(period_key(r["day"], period), []).append(r)
    out = []
    for k, rs in groups.items():
        last, first = rs[-1], rs[0]
        known = [r for r in rs if r["pnl_usd"] is not None]
        growth, n_ret = Decimal(1), 0
        for r in rs:
            if r["ret"] is not None:
                growth *= 1 + r["ret"]; n_ret += 1
        start_ur = first["prev_unrealized_usd"] if first["pnl_usd"] is not None else first["unrealized_usd"]
        out.append({"period": k, "from": first["prev_day"] if first["pnl_usd"] is not None else first["day"], "to": last["day"],
                    "days": len(rs),
                    "pnl_usd": sum((r["pnl_usd"] for r in known), Z) if known else None,
                    "realized_usd": sum((r["realized_usd"] for r in known), Z) if known else None,
                    "ret": (growth - 1) if n_ret else None,
                    "start_eval_usd": first["prev_eval_usd"] if first["pnl_usd"] is not None else first["eval_usd"],
                    "eval_usd": last["eval_usd"], "eval_krw": last["eval_krw"], "book_usd": last["book_usd"],
                    "unrealized_usd": last["unrealized_usd"],
                    "unrealized_chg_usd": (last["unrealized_usd"] - start_ur) if known and start_ur is not None else None,
                    "unrealized_rt": (last["unrealized_usd"] / last["book_usd"]) if last["book_usd"] > 0 else None,
                    "cash_usd": last["cash_usd"]})
    return out


# ---------- 표시 ----------
def money(x):
    if x is None:
        return "-"
    x = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    return ("-" if x < 0 else "") + "$" + f"{abs(x):,.2f}"


def sgn(x):
    if x is None:
        return "-"
    x = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    return ("+" if x > 0 else "") + money(x)


def pct(r):
    if r is None:
        return "-"
    p = (Decimal(r) * 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return ("+" if p > 0 else "") + f"{p}%"


def krw(x):
    return "-" if x is None else f"{Decimal(x).quantize(Decimal(1), rounding=ROUND_HALF_UP):,}원"


PERIOD_NAME = {"day": "일별", "week": "주별", "month": "월별", "year": "년별"}
COLS = [("기간", "period", str, 10), ("손익", "pnl_usd", sgn, 13), ("수익률", "ret", pct, 9),
        ("실현손익", "realized_usd", sgn, 13), ("평가이익", "unrealized_usd", sgn, 13),
        ("평가이익증감", "unrealized_chg_usd", sgn, 13), ("평가이익률", "unrealized_rt", pct, 9),
        ("평가금액", "eval_usd", money, 13), ("평가금액(원)", "eval_krw", krw, 16)]


def build_text(account, items, period, warns=()):
    w = lambda s, n: s + " " * max(0, n - sum(2 if ord(c) > 0x1100 else 1 for c in s))
    lines = [f"=== [{account}] {PERIOD_NAME[period]} 성과 (USD, 뉴욕 거래일 · 장 마감 기록 기준 · 수수료/세금 미반영) ==="]
    if not items:
        return "\n".join(lines + ["  기록이 없습니다. 먼저 python -m qt.perf record"])
    lines.append("  ".join(w(h, n) for h, _, _, n in COLS))
    for it in items:
        lines.append("  ".join(w(f(it[k]), n) for _, k, f, n in COLS))
    known = [it for it in items if it["pnl_usd"] is not None]
    if known:
        g = Decimal(1)
        for it in known:
            if it["ret"] is not None:
                g *= 1 + it["ret"]
        lines.append(f"  합계: 손익 {sgn(sum((i['pnl_usd'] for i in known), Z))} / "
                     f"실현손익 {sgn(sum((i['realized_usd'] for i in known), Z))} / 누적 수익률 {pct(g - 1)} "
                     f"({known[0]['from']} 이후)")
    if items and items[0]["pnl_usd"] is None:
        lines.append(f"  * {items[0]['to']} 는 첫 기록일(기준일)이라 손익을 계산하지 않았습니다.")
    for x in warns:
        lines.append(f"  ⚠ {x}")
    return "\n".join(lines)


def _csv_val(k, v):
    if v is None:
        return ""
    if isinstance(v, Decimal):
        q = Decimal("0.000001") if k in ("ret", "unrealized_rt") else (Decimal(1) if k == "eval_krw" else CENT)
        return str(v.quantize(q, rounding=ROUND_HALF_UP))
    return str(v)


def write_csv(path, account_items):
    keys = ["account"] + [k for _, k, _, _ in COLS] + ["from", "to", "days", "start_eval_usd", "book_usd", "cash_usd"]
    p = Path(path).expanduser()
    with p.open("w", newline="", encoding="utf-8-sig") as fh:          # 엑셀에서 한글이 깨지지 않게 BOM
        wr = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        wr.writeheader()
        for acct, items in account_items:
            for it in items:
                wr.writerow({k: _csv_val(k, it.get(k)) for k in keys} | {"account": acct})
    return p


def _day_arg(s):
    return s.replace("-", "") if s else None


def targets(a):
    if a.config:
        return [(a.account if a.account != "all" else Path(a.config).stem, a.config)]
    return list(ACCOUNTS.items()) if a.account == "all" else [(a.account, ACCOUNTS[a.account])]


def cmd_report(a):
    con = connect(a.db)
    accts = accounts_in(con) if a.account == "all" and not a.config else [t[0] for t in targets(a)]
    texts, dump = [], []
    for acct in accts:
        snaps, trades = load(con, acct)
        items = aggregate(daily_rows(snaps, trades), a.period, _day_arg(a.start), _day_arg(a.end))
        if a.period == "day" and a.last:
            items = items[-a.last:]
        warns = []
        if snaps and snaps[-1]["warnings"]:
            warns = [f"{snaps[-1]['day']} 기록 경고: {x}" for x in snaps[-1]["warnings"].splitlines()]
        texts.append(build_text(acct, items, a.period, warns))
        dump.append((acct, items))
    print("\n\n".join(texts) if texts else "기록이 없습니다. 먼저 python -m qt.perf record")
    if a.csv:
        print(f"\nCSV 저장: {write_csv(a.csv, dump)}")
    return 0


def cmd_show(a):
    con = connect(a.db)
    accts = accounts_in(con) if a.account == "all" and not a.config else [t[0] for t in targets(a)]
    for acct in accts:
        print(f"=== [{acct}] 저장된 기록 ===")
        print("  날짜      평가금액       매입금액       평가이익       그날 실현손익  주문가능USD   보유")
        for s in load(con, acct)[0][-(a.last or 10 ** 9):]:
            print(f"  {s['day']}  {money(_d(s['eval_usd'])):>13}  {money(_d(s['book_usd'])):>13}  "
                  f"{sgn(_d(s['unrealized_usd'])):>13}  {sgn(_d(s['realized_usd'])):>13}  {money(_d(s['cash_usd'])):>11}  "
                  f"{s['n_holdings']}")
    return 0


def cmd_orders(a):
    """키움 주문내역 원본 행 (읽기 전용, 진단용). 주문일/시각이 한국 기준인지, 체결수량이 어떻게 찍히는지 확인."""
    from . import weekly_report as wr
    from .core.broker import KiwoomIO, is_confirmed_empty_history
    rc = 0
    end = a.end.replace("-", "") if a.end else datetime.now(KST).strftime("%Y%m%d")
    for acct, path in targets(a):
        gl = json.loads(Path(path).expanduser().read_text()).get("global", {})
        try:
            hist = wr.account_orders(KiwoomIO(gl.get("profile", "quant_bin")), a.start.replace("-", ""), end)
        except Exception as exc:
            if not is_confirmed_empty_history(exc):
                print(f"[{acct}] 조회 실패: {type(exc).__name__}: {exc}"); rc = 1; continue
            hist = []
        rows = [r for r in hist if not a.symbol or str(r.get("stk_cd", "")).strip().upper() == a.symbol.upper()]
        print(f"=== [{acct}] 키움 주문내역 {a.start}~{end} (한국 날짜로 조회) {len(rows)}건 ===")
        print("  주문일    주문시각  종목    구분  주문수량 체결수량 미체결 체결단가    주문번호   상태")
        for r in sorted(rows, key=lambda r: (str(r.get("ord_dt", "")), str(r.get("ord_time", "")))):
            g = lambda k: str(r.get(k, "")).strip()
            print(f"  {g('ord_dt'):<9} {g('ord_time'):<9} {g('stk_cd'):<7} {g('slby_tp_nm'):<4} {int(_d(g('ord_qty')) or 0):>7} "
                  f"{int(_d(g('cntr_qty')) or 0):>8} {int(_d(g('ord_remnq')) or 0):>6} {g('cntr_uv'):>10}  {g('ord_no'):<10} "
                  f"{g('ord_stat_nm') or g('trde_tp')}")
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m qt.perf", description="계좌별 성과 기록/리포트 (읽기 전용, 주문 없음)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("record", "report", "show", "orders"):
        p = sub.add_parser(name)
        p.add_argument("--account", default="all", choices=["all", *ACCOUNTS])
        p.add_argument("--config", help="설정 파일 직접 지정 (계좌 이름은 --account, 없으면 파일 이름)")
        p.add_argument("--db", default=DB)
        if name == "record":
            p.add_argument("--day", help="기록 날짜 강제 지정 YYYYMMDD (기본: 장 마감한 최근 뉴욕 거래일)")
            p.add_argument("--overwrite", action="store_true", help="같은 날 기록이 있으면 덮어쓰기")
        if name == "report":
            p.add_argument("--period", default="day", choices=list(PERIOD_NAME))
            p.add_argument("--from", dest="start")
            p.add_argument("--to", dest="end")
            p.add_argument("--last", type=int, help="일별에서 최근 N일만")
            p.add_argument("--csv", help="CSV 로도 저장")
        if name == "show":
            p.add_argument("--last", type=int)
        if name == "orders":
            p.add_argument("--from", dest="start", required=True, help="시작일 YYYYMMDD (한국 날짜)")
            p.add_argument("--to", dest="end", help="종료일 (기본: 오늘 한국 날짜)")
            p.add_argument("--symbol")
    a = ap.parse_args(argv)
    return {"record": cmd_record, "report": cmd_report, "show": cmd_show, "orders": cmd_orders}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
