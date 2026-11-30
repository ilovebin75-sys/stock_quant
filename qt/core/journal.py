"""종목 무관 주문 의도 저널 (SQLite). (strategy_id, 거래일, slot) 당 1건만 예약 가능.

예약된 의도는 자동 재시도 불가. 전송 직전 RESERVED->UNKNOWN 으로 원자적 claim 하며,
응답이 불명확하면 UNKNOWN 으로 남아 사람이 확인하기 전까지 이후 주문을 막는다.
"""
import sqlite3
from contextlib import closing
from pathlib import Path

from .common import Blocked, now_utc

STATES = ("RESERVED", "ACKED", "UNKNOWN", "PARTIAL", "FILLED", "CANCELLED", "REJECTED")
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS intents (
  intent_key TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  symbol TEXT NOT NULL,
  trading_day TEXT NOT NULL,
  slot TEXT NOT NULL CHECK(length(slot)>0),
  side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
  qty INTEGER NOT NULL CHECK(qty>0),
  order_type TEXT NOT NULL,
  limit_price TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ({",".join("'%s'" % s for s in STATES)})),
  broker_order_no TEXT,
  filled_qty INTEGER NOT NULL DEFAULT 0 CHECK(filled_qty>=0 AND filled_qty<=qty),
  fill_price TEXT,
  request_json TEXT,
  response_json TEXT,
  sent_utc TEXT,
  created_utc TEXT NOT NULL,
  updated_utc TEXT NOT NULL,
  UNIQUE(strategy_id,trading_day,slot)
);
CREATE TABLE IF NOT EXISTS rebases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy_id TEXT NOT NULL,
  created_utc TEXT NOT NULL,
  trading_day TEXT NOT NULL,
  shares INTEGER NOT NULL CHECK(shares>=0),
  avg_cost TEXT NOT NULL,
  reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy_id TEXT NOT NULL,
  trading_day TEXT NOT NULL,
  slot TEXT NOT NULL,
  reason TEXT NOT NULL,
  side TEXT NOT NULL,
  qty INTEGER NOT NULL,
  order_type TEXT NOT NULL,
  price TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_utc TEXT NOT NULL,
  UNIQUE(strategy_id, trading_day, slot, reason)
);
CREATE TABLE IF NOT EXISTS send_claims (
  intent_key TEXT PRIMARY KEY,
  claimed_utc TEXT NOT NULL
);
"""


def _connect(path):
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    return con


def initialize(path):
    with closing(_connect(path)) as con:
        con.executescript(SCHEMA)


def reserve(path, *, strategy_id, symbol, trading_day, plan):
    if len(trading_day) != 8 or not trading_day.isdigit():
        raise Blocked("INVALID_TRADING_DAY")
    if plan.side not in ("BUY", "SELL") or type(plan.qty) is not int or plan.qty < 1:
        raise Blocked("INVALID_INTENT")
    key = f"{strategy_id}:{trading_day}:{plan.slot}"
    now = now_utc()
    with closing(_connect(path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT INTO intents (intent_key,strategy_id,symbol,trading_day,slot,side,qty,order_type,limit_price,"
                "state,created_utc,updated_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, strategy_id, symbol, trading_day, plan.slot, plan.side, plan.qty, plan.order_type,
                 str(plan.price), "RESERVED", now, now))
            con.execute("COMMIT")
        except sqlite3.IntegrityError:
            con.execute("ROLLBACK")
            raise Blocked("DUPLICATE_INTENT_BLOCKED")
    return key


def claim_send(path, key):
    """RESERVED -> UNKNOWN 선점. 성공한 호출자만 전송 가능하며 한 번 claim 되면 영구."""
    with closing(_connect(path)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("SELECT state FROM intents WHERE intent_key=?", (key,)).fetchone() != ("RESERVED",):
                con.execute("ROLLBACK"); return False
            if con.execute("SELECT 1 FROM send_claims WHERE intent_key=?", (key,)).fetchone():
                con.execute("ROLLBACK"); return False
            con.execute("INSERT INTO send_claims(intent_key,claimed_utc) VALUES(?,?)", (key, now_utc()))
            con.execute("UPDATE intents SET state='UNKNOWN',updated_utc=? WHERE intent_key=? AND state='RESERVED'",
                        (now_utc(), key))
            con.execute("COMMIT")
            return True
        except BaseException:
            con.execute("ROLLBACK")
            raise


def set_state(path, key, state, *, broker_order_no=None, filled_qty=None, expect=None):
    if state not in STATES:
        raise Blocked("UNKNOWN_STATE_" + state)
    sets, args = ["state=?", "updated_utc=?"], [state, now_utc()]
    if broker_order_no is not None:
        sets.append("broker_order_no=?"); args.append(broker_order_no)
    if filled_qty is not None:
        sets.append("filled_qty=?"); args.append(filled_qty)
    q = f"UPDATE intents SET {', '.join(sets)} WHERE intent_key=?"
    args.append(key)
    if expect:
        q += " AND state IN (%s)" % ",".join("?" * len(expect)); args.extend(expect)
    with closing(_connect(path)) as con:
        if con.execute(q, args).rowcount != 1:
            raise Blocked("STATE_TRANSITION_REJECTED_" + state)


def set_meta(path, key, **fields):
    allowed = ("request_json", "response_json", "sent_utc", "fill_price")
    with closing(_connect(path)) as con:
        for col, val in fields.items():
            if col not in allowed:
                raise ValueError(col)
            con.execute(f"UPDATE intents SET {col}=? WHERE intent_key=?", (val, key))


def intents(path, strategy_id=None):
    with closing(_connect(path)) as con:
        cur = con.execute("SELECT * FROM intents" + (" WHERE strategy_id=?" if strategy_id else "") +
                          " ORDER BY trading_day, slot", (strategy_id,) if strategy_id else ())
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def add_rebase(path, *, strategy_id, trading_day, shares, avg_cost, reason):
    """장부 기준점 재설정 기록 (수동 매매가 확인됐을 때). 이후 장부는 이 기준점 + 그 뒤 체결로 계산한다."""
    with closing(_connect(path)) as con:
        con.execute("INSERT INTO rebases(strategy_id,created_utc,trading_day,shares,avg_cost,reason) VALUES(?,?,?,?,?,?)",
                    (strategy_id, now_utc(), trading_day, shares, str(avg_cost), reason))


def rebase_reasons(path, strategy_id):
    """이 전략의 모든 기준점 재설정 사유 (입고 반영 여부 확인용)."""
    with closing(_connect(path)) as con:
        cur = con.execute("SELECT reason FROM rebases WHERE strategy_id=?", (strategy_id,))
        return [r[0] for r in cur.fetchall()]


def last_rebase(path, strategy_id):
    with closing(_connect(path)) as con:
        cur = con.execute("SELECT created_utc,trading_day,shares,avg_cost,reason FROM rebases WHERE strategy_id=? "
                          "ORDER BY id DESC LIMIT 1", (strategy_id,))
        r = cur.fetchone()
    return None if r is None else {"created_utc": r[0], "trading_day": r[1], "shares": r[2], "avg_cost": r[3], "reason": r[4]}


def record_skip(path, *, strategy_id, trading_day, plan, reason, detail):
    """안전검사로 주문이 나가지 못한 사실을 기록한다 (같은 날·슬롯·사유는 한 번만). 아침 리포트 메일이 읽는다."""
    with closing(_connect(path)) as con:
        con.execute("INSERT OR IGNORE INTO skips(strategy_id,trading_day,slot,reason,side,qty,order_type,price,detail,created_utc) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (strategy_id, trading_day, plan.slot, reason, plan.side, plan.qty, plan.order_type,
                     str(plan.price), detail, now_utc()))


def recent_skips(path, strategy_id, since_day):
    with closing(_connect(path)) as con:
        cur = con.execute("SELECT trading_day,slot,reason,side,qty,order_type,price,detail,created_utc FROM skips "
                          "WHERE strategy_id=? AND trading_day>=? ORDER BY trading_day, slot", (strategy_id, since_day))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
