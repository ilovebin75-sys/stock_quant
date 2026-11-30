"""Persistent QQQM order-intent journal. No order transport or broker calls.

A reserved intent is never auto-retryable, even if the process crashes before
receiving an ACK. A broker-side reconciliation is mandatory before resolution.
"""
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

SCHEMA = '''
CREATE TABLE IF NOT EXISTS intents (
  intent_key TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL CHECK(strategy_id='qqqm_ab_01'),
  symbol TEXT NOT NULL CHECK(symbol='QQQM'),
  trading_day TEXT NOT NULL,
  slot TEXT NOT NULL CHECK(slot IN ('A','B','TP','CYCLE_END')),
  side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
  qty INTEGER NOT NULL CHECK(qty>0),
  state TEXT NOT NULL CHECK(state IN ('RESERVED','ACKED','UNKNOWN','PARTIAL','FILLED','CANCELLED','REJECTED','RECONCILED')),
  broker_order_no TEXT,
  filled_qty INTEGER NOT NULL DEFAULT 0 CHECK(filled_qty>=0 AND filled_qty<=qty),
  created_utc TEXT NOT NULL,
  updated_utc TEXT NOT NULL,
  UNIQUE(strategy_id,trading_day,slot)
);
CREATE INDEX IF NOT EXISTS idx_intents_state ON intents(state);
'''

class JournalBlocked(Exception): pass

def _raw_connect(path, read_only=False):
    path = Path(path)
    if read_only:
        if not path.is_file():
            raise JournalBlocked('JOURNAL_NOT_INITIALIZED')
        return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute('PRAGMA busy_timeout=10000')
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA synchronous=FULL')
    return con

def initialize(path):
    with _connect(path) as con:
        con.executescript(SCHEMA)
    return status(path)

def status(path):
    with _connect(path, read_only=True) as con:
        rows = con.execute('SELECT state, COUNT(*) FROM intents GROUP BY state').fetchall()
    counts = dict(rows)
    return {'journal_initialized':True, 'intent_count':sum(counts.values()),
            'unresolved_count':sum(counts.get(x,0) for x in ('RESERVED','ACKED','UNKNOWN','PARTIAL')),
            'states':counts, 'auto_retry_unknown_allowed':False}

def reserve(path, *, trading_day, slot, side, qty):
    """Durably reserve once per day/slot; collision blocks even if prior intent resolved.

    This function does NOT transmit an order. Call only after broker preflight.
    """
    if len(trading_day)!=8 or not trading_day.isdigit():
        raise JournalBlocked('INVALID_TRADING_DAY')
    if slot not in ('A','B','TP','CYCLE_END') or side not in ('BUY','SELL') or type(qty) is not int or qty<1:
        raise JournalBlocked('INVALID_INTENT')
    if (slot in ('A','B')) != (side=='BUY'):
        raise JournalBlocked('SIDE_SLOT_MISMATCH')
    key=f'qqqm_ab_01:{trading_day}:{slot}'
    now=datetime.now(timezone.utc).isoformat()
    with _connect(path) as con:
        try:
            con.execute('BEGIN IMMEDIATE')
            con.execute('INSERT INTO intents (intent_key,strategy_id,symbol,trading_day,slot,side,qty,state,created_utc,updated_utc) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (key,'qqqm_ab_01','QQQM',trading_day,slot,side,qty,'RESERVED',now,now))
            con.execute('COMMIT')
        except sqlite3.IntegrityError:
            con.execute('ROLLBACK')
            raise JournalBlocked('DUPLICATE_INTENT_BLOCKED')
    return key

class _ClosingConnection:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection.__enter__()

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return self.connection.__exit__(
                exc_type, exc_value, traceback
            )
        finally:
            self.connection.close()


def _connect(*args, **kwargs):
    return _ClosingConnection(
        _raw_connect(*args, **kwargs)
    )
