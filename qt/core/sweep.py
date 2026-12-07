"""정리 루틴: 저널에 남은 '지난 접수 주문'과 '접수불명(UNKNOWN) 주문'을 키움 주문내역과 대조해 자동으로 정리한다.
(2026-12-04 bin/K2 합의 조건)
 ① FILLED 는 키움 체결수량·체결가로 기록  ② 부분체결은 체결분만 남기고 나머지는 취소  ③ 바꾸기 전에 저널 백업
 ④ 수량 불일치·키움 내역 없음·후보가 여러 건이면 건드리지 않고 경고만 남긴다.
- 지난 접수(ACKED/PARTIAL): 거래일 장이 끝난 주문(16:30 NY 이후)만 대상. 켜진/꺼진 전략 모두.
- 접수불명(UNKNOWN, 주문번호 없음): 같은 날(또는 다음 한국 날짜)·같은 종목·방향·수량의 장부 밖 키움 주문이 정확히 1건이면 연결(ACKED).
  0건이면 장 종료 10분 뒤부터 '주문이 들어가지 않음'(REJECTED). 2건 이상이거나 한 후보를 여러 건이 노리면 경고만.
- 주문은 절대 내지 않는다. 키움은 조회만, 저널만 고친다.
"""
import json
import shutil
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from . import journal
from .common import Blocked

OPEN_STATES = ("ACKED", "PARTIAL")
STALE_AFTER = time(16, 30)       # 거래일 장 종료 (엔진의 _session_over 와 같은 기준)
REJECT_AFTER = time(16, 40)      # 접수불명을 '들어가지 않음'으로 보기까지 기다리는 시각
WARN_REPEAT_HOURS = 12           # 같은 경고는 이 시간 안에 다시 알리지 않는다


def _int(v):
    try:
        return int(Decimal(str(v)))
    except Exception:
        return 0


def _okey(r):
    """키움 주문내역 한 줄의 (주문일, 주문번호)"""
    return (str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip())


def _next_day(d):
    return (datetime.strptime(d, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")


def session_over(now_ny, trading_day, after=STALE_AFTER):
    d = now_ny.strftime("%Y%m%d")
    return d > trading_day or (d == trading_day and now_ny.time() >= after)


def _fetch(io, symbol, start):
    return io.orders(SimpleNamespace(symbol=symbol, history_start=start))


def _find_row(it, rows):
    no = str(it["broker_order_no"] or "").strip()
    if not no:
        return None, "주문번호 없음"
    same = [r for r in rows if str(r.get("ord_no", "")).strip() == no]
    exact = [r for r in same if str(r.get("ord_dt", "")).strip() == it["trading_day"]]
    if len(exact) == 1:
        return exact[0], None
    if len(same) == 1:                     # 키움 주문일이 한국 날짜일 수 있어 번호로도 찾는다
        return same[0], None
    if not same:
        return None, "키움 내역에 없음"
    return None, "같은 주문번호가 여러 건"


def plan_stale(items, hist):
    plans, warns = [], []
    for it in items:
        row, why = _find_row(it, hist.get(it["symbol"], []))
        key = it["intent_key"]
        if row is None:
            warns.append(dict(key=f"stale:{key}", text=f"{key}: {why} -> 건드리지 않음"))
            continue
        q, f = _int(row.get("ord_qty")), _int(row.get("cntr_qty"))
        if q != it["qty"] or f > q:
            warns.append(dict(key=f"stale:{key}", text=f"{key}: 수량 불일치(장부 {it['qty']} / 키움 {q}, 체결 {f}) -> 건드리지 않음"))
            continue
        new = "FILLED" if f == q else "CANCELLED"
        px = str(Decimal(str(row.get("cntr_uv")))) if f else None
        plans.append(dict(kind="stale", it=it, new=new, filled=f, px=px,
                          text=f"{key} {it['side']} 주문 {q} 체결 {f}: {it['state']} -> {new}"))
    return plans, warns


def plan_unknown(items, hist, all_intents, now_ny):
    known = {(x["trading_day"], x["broker_order_no"]) for x in all_intents if x["broker_order_no"]}   # [2026-12-08] (거래일, 번호): 번호는 날짜마다 다시 매겨짐
    found = []
    for it in items:
        days = {it["trading_day"], _next_day(it["trading_day"])}
        want = "매수" if it["side"] == "BUY" else "매도"
        cands = [r for r in hist.get(it["symbol"], [])
                 if str(r.get("ord_dt", "")).strip() in days and want in str(r.get("slby_tp_nm", ""))
                 and _okey(r) not in known and (it["trading_day"], str(r.get("ord_no", "")).strip()) not in known
                 and _int(r.get("ord_qty")) == it["qty"]]
        found.append((it, cands))
    claims = {}
    for it, cands in found:
        for r in cands:
            claims[_okey(r)] = claims.get(_okey(r), 0) + 1
    plans, warns = [], []
    for it, cands in found:
        key = it["intent_key"]
        if len(cands) == 1 and claims[_okey(cands[0])] == 1:
            no = str(cands[0]["ord_no"]).strip()
            plans.append(dict(kind="unknown_link", it=it, new="ACKED", no=no,
                              text=f"{key}: 접수불명 -> 키움 주문번호 {no} 로 연결"))
        elif not cands:
            if session_over(now_ny, it["trading_day"], REJECT_AFTER):
                plans.append(dict(kind="unknown_reject", it=it, new="REJECTED",
                                  text=f"{key}: 접수불명 -> 키움에 주문 없음, 들어가지 않은 것으로 정리"))
        else:
            warns.append(dict(key=f"unknown:{key}", text=f"{key}: 접수불명인데 키움 후보가 {len(cands)}건(또는 다른 주문과 겹침) -> 앱에서 직접 확인 필요"))
    return plans, warns


def apply_plans(db, plans, warns):
    actions = []
    for p in plans:
        it = p["it"]
        try:
            if p["kind"] == "stale":
                if p["px"]:
                    journal.set_meta(db, it["intent_key"], fill_price=p["px"])
                journal.set_state(db, it["intent_key"], p["new"], filled_qty=p["filled"], expect=OPEN_STATES)
            elif p["kind"] == "unknown_link":
                journal.set_state(db, it["intent_key"], "ACKED", broker_order_no=p["no"], expect=("UNKNOWN",))
            else:
                journal.set_state(db, it["intent_key"], "REJECTED", expect=("UNKNOWN",))
            actions.append(dict(kind=p["kind"], key=it["intent_key"], strategy=it.get("strategy_id"), text=p["text"]))
        except Blocked as exc:
            warns.append(dict(key=f"apply:{it['intent_key']}", text=f"{it['intent_key']}: 기록 거절({exc}) -> 건드리지 않음"))
    return actions


def run_sweep(db, io, now_ny, apply=True):
    """-> dict(actions=[...], warnings=[...], backup=경로 또는 None). 정리할 게 없으면 키움을 조회하지 않는다."""
    db = str(Path(db).expanduser())
    rows = journal.intents(db)
    stale = [x for x in rows if x["state"] in OPEN_STATES and session_over(now_ny, x["trading_day"])]
    unknown = [x for x in rows if x["state"] == "UNKNOWN" and not x["broker_order_no"]]
    out = dict(actions=[], warnings=[], backup=None)
    if not stale and not unknown:
        return out
    start = {}
    for x in stale + unknown:
        s = start.get(x["symbol"])
        start[x["symbol"]] = x["trading_day"] if s is None else min(s, x["trading_day"])
    hist, bad = {}, set()
    for sym, st in start.items():
        try:
            hist[sym] = _fetch(io, sym, st)
        except Exception as exc:
            bad.add(sym)
            out["warnings"].append(dict(key=f"history:{sym}", text=f"{sym}: 키움 주문내역 조회 실패({type(exc).__name__}) -> 이번엔 정리하지 않음"))
    stale = [x for x in stale if x["symbol"] not in bad]
    unknown = [x for x in unknown if x["symbol"] not in bad]
    p1, w1 = plan_stale(stale, hist)
    p2, w2 = plan_unknown(unknown, hist, rows, now_ny)
    plans, warns = p1 + p2, w1 + w2
    if apply and plans:
        bak = db + ".bak_" + now_ny.strftime("%Y%m%d_%H%M%S") + "_sweep"
        shutil.copy(db, bak)
        out["backup"] = bak
        out["actions"] = apply_plans(db, plans, warns)
    elif plans:                                                     # 보기만
        out["actions"] = [dict(kind=p["kind"], key=p["it"]["intent_key"], strategy=p["it"].get("strategy_id"),
                               text="(보기만) " + p["text"]) for p in plans]
    out["warnings"].extend(warns)
    return out


# ---------------------------------------------------------------------------------------------
# 기록 / 알림 / 아침 리포트 한 줄
# ---------------------------------------------------------------------------------------------
def log_path(db):
    return Path(str(db)).expanduser().parent / "sweep_log.jsonl"


def _read_log(path):
    p = Path(path)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def new_warnings(path, warnings, now):
    """최근 WARN_REPEAT_HOURS 안에 이미 알린 경고는 뺀다."""
    since = (now - timedelta(hours=WARN_REPEAT_HOURS)).isoformat()
    seen = {w["key"] for e in _read_log(path) if e.get("t", "") >= since for w in e.get("warnings", [])}
    return [w for w in warnings if w["key"] not in seen]


def append_log(path, result, now):
    if not result["actions"] and not result["warnings"]:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(t=now.isoformat(), actions=result["actions"], warnings=result["warnings"],
                                 backup=result.get("backup")), ensure_ascii=False) + "\n")


def run_and_log(db, io, now_ny, apply=True):
    """run_sweep + 새 경고만 걸러 기록. -> (result, 새 경고 목록)"""
    res = run_sweep(db, io, now_ny, apply=apply)
    lp = log_path(db)
    fresh = new_warnings(lp, res["warnings"], now_ny)
    if apply:
        append_log(lp, dict(actions=res["actions"], warnings=fresh, backup=res["backup"]), now_ny)
    return res, fresh


def summary_line(db, now, hours=24):
    since = (now - timedelta(hours=hours)).isoformat()
    ev = [e for e in _read_log(log_path(db)) if e.get("t", "") >= since]
    acts = [a for e in ev for a in e.get("actions", [])]
    warns = [w for e in ev for w in e.get("warnings", [])]
    if not acts and not warns:
        return "정리 루틴(최근 24시간): 정리할 것 없음"
    stale = sum(1 for a in acts if a["kind"] == "stale")
    unk = sum(1 for a in acts if a["kind"].startswith("unknown"))
    bits = [f"지난 접수 {stale}건", f"접수불명 {unk}건"]
    if warns:
        bits.append(f"⚠경고 {len(warns)}건(앱 확인 필요)")
    return "정리 루틴(최근 24시간): " + ", ".join(bits)
