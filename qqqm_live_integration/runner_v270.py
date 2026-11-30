#!/usr/bin/env python3
"""V270: QQQM A/B 실전 실행기 (기존 v144 저널 / v150 전략 규칙 위에 얹는 마지막 구간).

기본 동작은 DRY-RUN(주문 전송 없음). 실제 전송은 아래 4가지를 모두 만족할 때만 가능:
  1) --live 플래그
  2) 환경변수 QQQM_LIVE_ARM == 'I_ACCEPT_REAL_ORDERS_<오늘 NY 날짜 YYYYMMDD>'  (날짜 종속, 하루만 유효)
  3) config.order_spec.verified == true  (사용자가 키움 주문 API 명세와 대조 후 직접 true)
  4) 모든 사전점검(세션/잔고-장부 일치/미체결/현금/호가) 통과

원칙: 전송 직전에 RESERVED->UNKNOWN 으로 원자적 claim 후 1회만 전송. 응답이 불명확하면
UNKNOWN 유지, 자동 재전송 절대 없음, 사람이 확인 전까지 이후 주문 차단.
"""
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from order_journal_v144 import initialize, reserve, JournalBlocked, _connect

NY = ZoneInfo("America/New_York")
CENT = Decimal("0.01")
INITIAL_SHARES = 1
INITIAL_COST = Decimal("276.73")          # 기존 장부의 시드 포지션 (주문 000042873)
ACK_OK_CODES = ("0", "0000")


class Blocked(Exception):
    pass


CYCLE_LEN = 40


def cycle_position(n_sessions):
    """first_live_date 부터 오늘까지 거래일 수 n -> (사이클 번호, 사이클 내 일차). 40일 후 자동 새 사이클."""
    if type(n_sessions) is not int or n_sessions < 1:
        raise Blocked("SESSION_COUNT_INVALID")
    return (n_sessions - 1) // CYCLE_LEN + 1, (n_sessions - 1) % CYCLE_LEN + 1


# ---------------------------------------------------------------- 설정
DEFAULT_CONFIG = {
    "first_live_date": None,               # 사이클 1일차 (미국장 거래일, 'YYYY-MM-DD'). 반드시 사용자가 지정
    "journal_path": "~/stock_quant/qqqm_live_integration/state/qqqm_intents_v144.sqlite3",
    "profile": "quant_bin",
    "b_start_ny": "09:45",                 # B(지정가) 제출 가능 시작
    "a_start_ny": "15:30",                 # A(LOC) 제출 가능 시작
    "a_end_ny": "15:50",                   # A 제출 마감 (이후엔 제출하지 않음)
    "close_buffer_min": 5,                 # 정규장 종료 N분 전부터 신규 제출 금지
    "max_order_notional_usd": "400",       # 1주문 최대 금액 (limit 가격 x 수량)
    "a_ref_multiplier": "1.10",
    "b_below_avg_usd": "1.00",
    "order_spec": {"verified": False},
}


def load_config(path=None):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if path:
        user = json.loads(Path(path).expanduser().read_text())
        for k, v in user.items():
            cfg[k] = v
    return cfg


def dec(value, name):
    if isinstance(value, bool):
        raise Blocked(name + "_INVALID")
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise Blocked(name + "_INVALID")
    if not d.is_finite() or d < 0:
        raise Blocked(name + "_INVALID")
    return d


def hhmm(s):
    h, m = s.split(":")
    return time(int(h), int(m))


# ---------------------------------------------------------------- 저널 확장 (같은 DB, 별도 테이블)
META_SCHEMA = """
CREATE TABLE IF NOT EXISTS intent_meta_v270 (
  intent_key TEXT PRIMARY KEY,
  order_type TEXT NOT NULL,
  limit_price TEXT NOT NULL,
  request_json TEXT,
  response_json TEXT,
  sent_utc TEXT,
  fill_price TEXT
);
CREATE TABLE IF NOT EXISTS send_claims_v270 (
  intent_key TEXT PRIMARY KEY,
  claimed_utc TEXT NOT NULL
);
"""


def setup(db):
    initialize(db)
    with _connect(db) as con:
        con.executescript(META_SCHEMA)


def _now_utc():
    return datetime.now(timezone.utc).isoformat()


def set_meta(db, key, **fields):
    with _connect(db) as con:
        con.execute("INSERT OR IGNORE INTO intent_meta_v270(intent_key,order_type,limit_price) VALUES(?,?,?)",
                    (key, fields.pop("order_type", "?"), fields.pop("limit_price", "0")))
        for col, val in fields.items():
            if col not in ("request_json", "response_json", "sent_utc", "fill_price", "order_type", "limit_price"):
                raise ValueError(col)
            con.execute(f"UPDATE intent_meta_v270 SET {col}=? WHERE intent_key=?", (val, key))


def set_state(db, key, state, *, broker_order_no=None, filled_qty=None, expect=None):
    sets, args = ["state=?", "updated_utc=?"], [state, _now_utc()]
    if broker_order_no is not None:
        sets.append("broker_order_no=?"); args.append(broker_order_no)
    if filled_qty is not None:
        sets.append("filled_qty=?"); args.append(filled_qty)
    q = f"UPDATE intents SET {', '.join(sets)} WHERE intent_key=?"
    args.append(key)
    if expect:
        q += " AND state IN (%s)" % ",".join("?" * len(expect)); args.extend(expect)
    with _connect(db) as con:
        cur = con.execute(q, args)
        if cur.rowcount != 1:
            raise Blocked("STATE_TRANSITION_REJECTED_" + state)


def intents(db):
    with closing(sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True, timeout=10)) as con:
        cols = [c[1] for c in con.execute("PRAGMA table_info(intents)")]
        rows = con.execute("SELECT * FROM intents ORDER BY trading_day, slot").fetchall()
        meta = {r[0]: r for r in con.execute(
            "SELECT intent_key,order_type,limit_price,fill_price FROM intent_meta_v270")}
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        m = meta.get(d["intent_key"])
        d["order_type"], d["limit_price"], d["fill_price"] = (m[1], m[2], m[3]) if m else (None, None, None)
        out.append(d)
    return out


def claim_send(db, key):
    """RESERVED -> UNKNOWN 을 원자적으로 선점. 성공한 호출자만 전송 가능. 한 번 claim 되면 영구."""
    with closing(sqlite3.connect(str(db), timeout=10, isolation_level=None)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute("SELECT state FROM intents WHERE intent_key=?", (key,)).fetchone()
            if row != ("RESERVED",):
                con.execute("ROLLBACK"); return False
            if con.execute("SELECT 1 FROM send_claims_v270 WHERE intent_key=?", (key,)).fetchone():
                con.execute("ROLLBACK"); return False
            con.execute("INSERT INTO send_claims_v270(intent_key,claimed_utc) VALUES(?,?)", (key, _now_utc()))
            con.execute("UPDATE intents SET state='UNKNOWN',updated_utc=? WHERE intent_key=? AND state='RESERVED'",
                        (_now_utc(), key))
            con.execute("COMMIT")
            return True
        except BaseException:
            con.execute("ROLLBACK")
            raise


# ---------------------------------------------------------------- 장부(저널) 기반 포지션
def ledger_position(db):
    """시드(1주 @276.73) + 저널의 체결분. 매도는 평균단가 불변(이동평균). 매도 전송은 이 버전에서 비활성."""
    shares, cost = INITIAL_SHARES, INITIAL_COST * INITIAL_SHARES
    for it in intents(db):
        q = it["filled_qty"]
        if not q:
            continue
        if it["fill_price"] is None:
            raise Blocked("FILLED_INTENT_WITHOUT_FILL_PRICE_" + it["intent_key"])
        px = dec(it["fill_price"], "FILL_PRICE")
        if it["side"] == "BUY":
            shares += q; cost += px * q
        else:
            avg = cost / shares
            shares -= q; cost = avg * shares
    avg = (cost / shares).quantize(CENT, rounding=ROUND_HALF_UP) if shares else Decimal("0")
    return {"shares": shares, "avg_cost": avg}


# ---------------------------------------------------------------- 가격 계획
def plan_prices(avg_cost, ref_price, cfg):
    a = (ref_price * dec(cfg["a_ref_multiplier"], "A_MULT")).quantize(CENT, rounding=ROUND_HALF_UP)
    b = (avg_cost - dec(cfg["b_below_avg_usd"], "B_BELOW")).quantize(CENT, rounding=ROUND_HALF_UP)
    if b <= 0:
        raise Blocked("B_LIMIT_NONPOSITIVE")
    return a, b


# ---------------------------------------------------------------- 전송 (실제 키움 호출은 transport 가 담당)
def classify_ack(resp):
    body = getattr(resp, "body", resp)
    if not isinstance(body, dict):
        return "UNKNOWN", None, "NON_OBJECT_RESPONSE"
    code = str(body.get("return_code"))
    no = str(body.get("ord_no", "")).strip()
    if code in ACK_OK_CODES and re.fullmatch(r"\d{6,20}", no):
        return "ACKED", no, "OK"
    if code in ACK_OK_CODES:
        return "UNKNOWN", None, "ACCEPTED_BUT_NO_ORDER_NO"     # 접수됐을 수 있음 -> 수동 확인
    if "return_code" in body and code not in ("None", ""):
        return "REJECTED", None, "BROKER_RETURN_CODE_" + code  # 명시적 거절
    return "UNKNOWN", None, "UNPARSEABLE"


class LiveTransport:
    """spec(order_spec) 에 적힌 대로만 body 를 만든다. 명세 미검증/누락이면 전송 거부.
    client 는 kiwoom.core.runtime.get_client(profile=...) 가 돌려주는 객체(.request 보유)."""

    def __init__(self, client, spec):
        self.client, self.spec = client, spec

    def build(self, side, order_type, qty, price):
        s = self.spec
        if s.get("verified") is not True:
            raise Blocked("ORDER_SPEC_NOT_VERIFIED_BY_USER")
        leg = s.get(side.lower())
        if not isinstance(leg, dict) or not leg.get("api_id") or not leg.get("path"):
            raise Blocked("ORDER_SPEC_MISSING_" + side)
        code = (leg.get("trde_tp") or {}).get(order_type)
        if not code:
            raise Blocked(f"ORDER_SPEC_MISSING_TRDE_TP_{side}_{order_type}")
        body = {"stex_tp": leg.get("stex_tp", "ND"), "stk_cd": "QQQM", "ord_qty": str(qty),
                "ord_uv": f"{Decimal(str(price)):.2f}", "trde_tp": str(code)}
        return {"api_id": leg["api_id"], "path": leg["path"], "method": "POST", "body": body}

    def send(self, req):
        # 재시도/재인증 재전송 금지
        return self.client.request(**req, retry_on_auth_failure=False)


class CliTransport:
    """kiwoomcli 'overseas orders buy' 로 전송. 인자 검증은 키움 CLI 가 수행한다.
    dry-run 에서는 --confirm 없이 '미전송 주문 확인' 만 호출(preview)한다."""
    ORDER_TYPES = {"LOC": "loc", "LIMIT": "limit"}      # 명세: limit=00, loc=30 (kiwoomcli --help 로 확인됨)

    def __init__(self, exe, profile, spec, timeout=45):
        self.exe, self.profile, self.spec, self.timeout = exe, profile, spec, timeout

    def build(self, side, order_type, qty, price):
        if self.spec.get("verified") is not True:
            raise Blocked("ORDER_SPEC_NOT_VERIFIED_BY_USER")
        if side != "BUY":
            raise Blocked("ONLY_BUY_SUPPORTED")
        ot = self.ORDER_TYPES.get(order_type)
        if not ot or type(qty) is not int or qty < 1:
            raise Blocked("INVALID_ORDER_ARGS")
        argv = [self.exe, "overseas", "orders", "buy", "--exchange", "NASDAQ", "--code", "QQQM",
                "--qty", str(qty), "--order-type", ot, "--price", f"{Decimal(str(price)):.2f}",
                "--profile", self.profile, "--format", "json"]
        return {"argv": argv}

    def preview(self, req):
        import subprocess
        argv = list(req["argv"])
        if "--confirm" in argv:
            raise Blocked("PREVIEW_MUST_NOT_CONTAIN_CONFIRM")
        r = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)
        return {"exit_code": r.returncode, "stdout": r.stdout[-600:], "stderr": r.stderr[-300:]}

    def send(self, req):
        import subprocess
        argv = list(req["argv"]) + ["--confirm"]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)   # TimeoutExpired -> 호출자가 UNKNOWN 처리
        try:
            body = json.loads(r.stdout)
        except ValueError:
            return {"cli_exit_code": r.returncode, "unparseable": True}
        return body if isinstance(body, dict) else {"cli_exit_code": r.returncode, "unparseable": True}


# ---------------------------------------------------------------- 사전점검 + 실행
@dataclass
class Snapshot:
    broker_qty: int
    broker_poss_qty: int
    broker_avg_cost: Decimal | None
    open_orders: int
    cash_orderable: Decimal
    ask: Decimal
    bid: Decimal
    quote_date: str
    cash_date: str


def preflight(cfg, db, sessions, io, now):
    ny = now.astimezone(NY)
    s = sessions.info(ny, cfg["first_live_date"])
    if not s["is_session"]:
        return {"status": "NO_ACTION", "reason": "US_MARKET_CLOSED"}, None, None
    if not 1 <= s["cycle_day"] <= 40:
        raise Blocked("CYCLE_DAY_%s_OUT_OF_1_40" % s["cycle_day"])
    if not (s["open"] <= ny < s["close"]):
        return {"status": "NO_ACTION", "reason": "OUTSIDE_REGULAR_SESSION"}, None, None

    reconcile(db, io, ny)                                      # 읽기전용 대사 먼저
    today = ny.strftime("%Y%m%d")
    for it in intents(db):
        if it["state"] in ("UNKNOWN", "RESERVED"):
            raise Blocked(f"UNRESOLVED_INTENT_{it['intent_key']}_{it['state']}_MANUAL_RECONCILE_REQUIRED")
        if it["state"] in ("ACKED", "PARTIAL") and it["trading_day"] != today:
            raise Blocked(f"STALE_OPEN_INTENT_{it['intent_key']}")

    snap = io.snapshot()
    ledger = ledger_position(db)
    if snap.broker_qty != ledger["shares"] or snap.broker_poss_qty != snap.broker_qty:
        raise Blocked(f"BROKER_LEDGER_QTY_MISMATCH_broker={snap.broker_qty}_ledger={ledger['shares']}")
    if snap.broker_avg_cost is not None:
        if abs(snap.broker_avg_cost - ledger["avg_cost"]) / ledger["avg_cost"] > Decimal("0.01"):
            raise Blocked("BROKER_LEDGER_AVG_COST_DIVERGES_OVER_1PCT")
    if snap.quote_date != today or snap.cash_date != today:
        raise Blocked("QUOTE_OR_CASH_DATE_NOT_CURRENT_NY")
    if not (snap.bid > 0 and snap.ask >= snap.bid):
        raise Blocked("QUOTE_INVALID")
    my_open = sum(1 for it in intents(db) if it["state"] in ("ACKED", "PARTIAL"))
    if snap.open_orders != my_open:
        raise Blocked(f"OPEN_ORDER_COUNT_MISMATCH_broker={snap.open_orders}_journal={my_open}")
    return {"status": "OK", "cycle_no": s.get("cycle_no"), "cycle_day": s["cycle_day"]}, (snap, ledger, s), ny


def due_slots(cfg, ny, s, existing_today):
    close = s["close"]
    out = []
    buffer_ok = (close - ny).total_seconds() > int(cfg["close_buffer_min"]) * 60
    if buffer_ok and "B" not in existing_today and ny.time() >= hhmm(cfg["b_start_ny"]):
        out.append("B")
    if buffer_ok and "A" not in existing_today and hhmm(cfg["a_start_ny"]) <= ny.time() < hhmm(cfg["a_end_ny"]):
        out.append("A")
    return out


def run_once(cfg, db, sessions, io, now, *, live=False, transport=None, arm_env=None):
    db = Path(db).expanduser()
    setup(db)
    report = {"live": live, "orders": [], "signals": [], "broker_orders_sent": 0}
    if live:
        ny_day = now.astimezone(NY).strftime("%Y%m%d")
        if arm_env != "I_ACCEPT_REAL_ORDERS_" + ny_day:
            raise Blocked("LIVE_NOT_ARMED_FOR_TODAY")
        if transport is None:
            raise Blocked("NO_TRANSPORT")
    try:
        pf, ctx, ny = preflight(cfg, db, sessions, io, now)
    except Blocked as exc:
        report.update(status="BLOCKED", reason=str(exc))
        return report
    report["preflight"] = pf
    if ctx is None:
        report.update(status=pf["status"], reason=pf["reason"])
        return report
    snap, ledger, s = ctx
    today = ny.strftime("%Y%m%d")
    existing_today = {it["slot"] for it in intents(db) if it["trading_day"] == today}
    a_price, b_price = plan_prices(ledger["avg_cost"], snap.ask, cfg)
    cap = dec(cfg["max_order_notional_usd"], "CAP")
    reserved_cash = sum((dec(it["limit_price"], "P") * (it["qty"] - it["filled_qty"])
                         for it in intents(db) if it["state"] in ("ACKED", "PARTIAL") and it["side"] == "BUY"),
                        Decimal("0"))
    cash_left = snap.cash_orderable - reserved_cash
    plan = {"A": ("LOC", a_price), "B": ("LIMIT", b_price)}

    for slot in due_slots(cfg, ny, s, existing_today):
        otype, price = plan[slot]
        item = {"slot": slot, "type": otype, "price": str(price), "qty": 1}
        if price > cap:
            item["status"] = "SKIPPED_OVER_NOTIONAL_CAP"; report["orders"].append(item); continue
        if slot == "A" and price > snap.ask * Decimal("1.15"):
            item["status"] = "SKIPPED_A_PRICE_INSANE"; report["orders"].append(item); continue
        if cash_left < price:
            item["status"] = "SKIPPED_INSUFFICIENT_ORDERABLE_CASH"; report["orders"].append(item); continue
        try:
            req = (transport or LiveTransport(None, cfg["order_spec"])).build("BUY", otype, 1, price)
        except Blocked as exc:
            item["status"] = "BLOCKED_" + str(exc)
            if not live:
                item["note"] = "DRY-RUN: order_spec 검증 후 실제 body 가 여기에 표시됩니다"
            report["orders"].append(item); continue
        item["request"] = req
        if not live:
            item["status"] = "DRY_RUN_NOT_SENT"
            if hasattr(transport, "preview"):
                try:
                    item["cli_preview"] = transport.preview(req)
                except Exception as exc:
                    item["cli_preview"] = {"error": type(exc).__name__}
            report["orders"].append(item); continue
        try:
            key = reserve(db, trading_day=today, slot=slot, side="BUY", qty=1)
        except JournalBlocked as exc:
            item["status"] = "BLOCKED_" + str(exc); report["orders"].append(item); continue
        set_meta(db, key, order_type=otype, limit_price=str(price), request_json=json.dumps(req))
        if not claim_send(db, key):
            item["status"] = "BLOCKED_DUPLICATE_SEND"; report["orders"].append(item); continue
        try:
            resp = transport.send(req)               # <- 전체 프로세스에서 이 줄이 유일한 실주문 지점
            report["broker_orders_sent"] += 1
        except BaseException as exc:                 # 타임아웃/예외: 접수 여부 모름 -> UNKNOWN 유지
            set_meta(db, key, response_json=json.dumps({"exception": type(exc).__name__}), sent_utc=_now_utc())
            item.update(status="UNKNOWN_EXCEPTION_NO_RETRY", intent_key=key)
            report["orders"].append(item); report["status"] = "BLOCKED"
            report["reason"] = "SEND_EXCEPTION_UNKNOWN_STATE_MANUAL_RECONCILE_REQUIRED"
            return report
        state, ord_no, why = classify_ack(resp)
        if state == "ACKED" and any(i["broker_order_no"] == ord_no for i in intents(db)):
            state, ord_no, why = "UNKNOWN", None, "DUPLICATE_BROKER_ORDER_NO_ACROSS_INTENTS"   # 이중 반영 방지
        body = getattr(resp, "body", resp)
        set_meta(db, key, response_json=json.dumps(body, default=str), sent_utc=_now_utc())
        if state == "ACKED":
            set_state(db, key, "ACKED", broker_order_no=ord_no, expect=("UNKNOWN",))
            cash_left -= price
        elif state == "REJECTED":
            set_state(db, key, "REJECTED", expect=("UNKNOWN",))
        item.update(status=state, reason=why, intent_key=key, broker_order_no=ord_no)
        report["orders"].append(item)
        if state == "UNKNOWN":
            report["status"] = "BLOCKED"; report["reason"] = "ACK_UNCLEAR_MANUAL_RECONCILE_REQUIRED"
            return report

    # 매도: 실행 정책(주문유형/가격)이 미정 -> 신호만 출력, 전송 안 함
    if ledger["shares"] >= 2:
        report["signals"].append({"note": "SELL_SIGNAL_CHECK_REQUIRED_MANUALLY",
                                  "detail": "보유 2주 이상: strategy_rules_v150.decide() 로 TP/CYCLE_END 확인 후 수동 집행"})
    report.setdefault("status", "OK")
    return report


# ---------------------------------------------------------------- 읽기전용 대사 (브로커 체결내역 -> 저널)
def reconcile(db, io, ny):
    rows = io.orders_today_and_before()
    by_key = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in rows}
    known = {it["broker_order_no"] for it in intents(db) if it["broker_order_no"]}
    for it in intents(db):
        if it["state"] not in ("ACKED", "PARTIAL", "UNKNOWN"):
            continue
        row = by_key.get((it["trading_day"], it["broker_order_no"] or ""))
        if row is None and it["state"] == "UNKNOWN" and not it["broker_order_no"]:
            want = "매수" if it["side"] == "BUY" else "매도"
            cands = [r for (d, n), r in by_key.items()
                     if d == it["trading_day"] and n not in known and r.get("slby_tp_nm") == want
                     and int(Decimal(str(r.get("ord_qty", "0")))) == it["qty"]]
            if len(cands) == 1:       # 유일 후보일 때만 자동 연결
                row = cands[0]
                set_state(db, it["intent_key"], "ACKED", broker_order_no=str(row["ord_no"]).strip(), expect=("UNKNOWN",))
                it["state"], it["broker_order_no"] = "ACKED", str(row["ord_no"]).strip()
                known.add(it["broker_order_no"])
        if row is None:
            continue
        if str(row.get("stk_cd", "")).strip() != "QQQM":
            raise Blocked("RECONCILE_SYMBOL_MISMATCH")
        ord_qty = int(Decimal(str(row.get("ord_qty", "0"))))
        filled = int(Decimal(str(row.get("cntr_qty", "0"))))
        remain = int(Decimal(str(row.get("ord_remnq", "0"))))
        if ord_qty != it["qty"] or filled > ord_qty:
            raise Blocked("RECONCILE_QTY_MISMATCH")
        if filled:
            set_meta(db, it["intent_key"], fill_price=str(dec(row.get("cntr_uv"), "CNTR_UV")))
        if filled == ord_qty:
            new = "FILLED"
        elif filled > 0 and remain > 0:
            new = "PARTIAL"
        elif filled == 0 and remain == 0 and _session_over(ny, it["trading_day"]):
            new = "CANCELLED"                          # 장 종료 후 미체결 소멸 (LOC 미충족 등)
        else:
            new = "ACKED" if it["state"] == "UNKNOWN" else it["state"]
        if new != it["state"] or filled != it["filled_qty"]:
            set_state(db, it["intent_key"], new, filled_qty=filled)


def _session_over(ny, trading_day):
    d = ny.strftime("%Y%m%d")
    return d > trading_day or (d == trading_day and ny.time() >= time(16, 30))
