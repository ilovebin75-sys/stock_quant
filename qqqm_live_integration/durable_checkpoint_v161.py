"""Fail-closed, atomic SQLite cumulative checkpoints. No broker order transport.

This is a standalone opt-in checkpoint store. --live-check NEVER writes it.
Each apply must be associated with a separately authenticated broker order;
this module does not authenticate broker responses or authorize trading.
"""
import sqlite3
from decimal import Decimal, InvalidOperation
from cumulative_replay_v160 import replay, ReplayBlocked

class CheckpointBlocked(ValueError): pass

DDL = """CREATE TABLE IF NOT EXISTS cumulative_checkpoint_v161 (
 order_no TEXT PRIMARY KEY, symbol TEXT NOT NULL CHECK(symbol='QQQM'),
 side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
 order_qty INTEGER NOT NULL CHECK(order_qty>0),
 filled_qty INTEGER NOT NULL CHECK(filled_qty>=0 AND filled_qty<=order_qty),
 notional_usd TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>=0),
 updated_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
)"""

def _connect(path):
    conn=sqlite3.connect(str(path),timeout=5,isolation_level=None)
    conn.execute('PRAGMA busy_timeout=5000')
    conn.execute('PRAGMA synchronous=FULL')
    return conn

def _decimal(value):
    try: d=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError): raise CheckpointBlocked('NOTIONAL_INVALID')
    if not d.is_finite() or d<0: raise CheckpointBlocked('NOTIONAL_INVALID')
    return d

def read_checkpoint(path,order_no):
    """No create/write: missing DB is a missing checkpoint, not a zero checkpoint."""
    from pathlib import Path
    if not Path(path).is_file(): raise CheckpointBlocked('CHECKPOINT_DB_MISSING')
    conn=sqlite3.connect('file:'+Path(path).resolve().as_posix()+'?mode=ro',uri=True)
    try:
        row=conn.execute('SELECT order_no,symbol,side,order_qty,filled_qty,notional_usd,version FROM cumulative_checkpoint_v161 WHERE order_no=?',(str(order_no),)).fetchone()
        if row is None: raise CheckpointBlocked('CHECKPOINT_ORDER_MISSING')
        _decimal(row[5]); return dict(zip(('order_no','symbol','side','order_qty','filled_qty','notional_usd','version'),row))
    except sqlite3.OperationalError as e:
        if 'no such table' in str(e): raise CheckpointBlocked('CHECKPOINT_TABLE_MISSING') from e
        raise CheckpointBlocked('CHECKPOINT_READ_FAILED') from e
    except sqlite3.Error as e: raise CheckpointBlocked('CHECKPOINT_READ_FAILED') from e
    finally: conn.close()

def apply_snapshots(path, snapshots, *, order_no, order_qty, side='BUY', expected_version=None, inject_failure=False):
    """Atomic compare-and-swap with BEGIN IMMEDIATE; no implicit order authorization.

    A first-ever checkpoint requires expected_version=-1. For existing orders,
    caller must supply version from a prior verified read. Never silently reset.
    """
    if expected_version is None or not isinstance(expected_version,int) or isinstance(expected_version,bool) or expected_version < -1:
        raise CheckpointBlocked('EXPECTED_VERSION_REQUIRED')
    if not str(order_no).strip(): raise CheckpointBlocked('ORDER_ID_REQUIRED')
    conn=_connect(path)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(DDL)
        row=conn.execute('SELECT symbol,side,order_qty,filled_qty,notional_usd,version FROM cumulative_checkpoint_v161 WHERE order_no=?',(str(order_no),)).fetchone()
        if row is None:
            if expected_version!=-1: raise CheckpointBlocked('CHECKPOINT_MISSING_NO_RESET')
            prior_filled=0; prior_notional='0'; version=-1
        else:
            symbol, old_side, old_qty, prior_filled, prior_notional, version=row
            if symbol!='QQQM' or old_side!=side or old_qty!=order_qty:
                raise CheckpointBlocked('ORDER_IDENTITY_CONFLICT')
            if version!=expected_version: raise CheckpointBlocked('STALE_CHECKPOINT_VERSION')
        try:
            outcome=replay(snapshots,order_qty,order_no=order_no,side=side,
                           prior_filled=prior_filled,prior_notional=prior_notional)
        except ReplayBlocked as e: raise CheckpointBlocked('REPLAY_'+str(e)) from e
        new_filled=outcome['checkpoint_filled_qty']
        new_notional=_decimal(outcome['checkpoint_notional_usd'])
        if row is not None and new_filled==prior_filled and new_notional==_decimal(prior_notional):
            conn.execute('COMMIT')
            return {'status':'UNCHANGED_DUPLICATE_SNAPSHOT','version':version,
                    'filled_qty':new_filled,'notional_usd':str(new_notional),'new_deltas':[],
                    'safe_to_enable_live_orders':False}
        if row is None:
            conn.execute('INSERT INTO cumulative_checkpoint_v161(order_no,symbol,side,order_qty,filled_qty,notional_usd,version) VALUES(?,?,?,?,?,?,0)',
                         (str(order_no),'QQQM',side,order_qty,new_filled,str(new_notional)))
            next_version=0
        else:
            cur=conn.execute("UPDATE cumulative_checkpoint_v161 SET filled_qty=?,notional_usd=?,version=version+1,updated_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE order_no=? AND version=?",
                             (new_filled,str(new_notional),str(order_no),version))
            if cur.rowcount!=1: raise CheckpointBlocked('CONCURRENT_VERSION_CONFLICT')
            next_version=version+1
        if inject_failure: raise CheckpointBlocked('INJECTED_FAILURE_ROLLBACK')
        conn.execute('COMMIT')
        return {'status':'ATOMIC_CHECKPOINT_COMMITTED','version':next_version,
                'filled_qty':new_filled,'notional_usd':str(new_notional),
                'new_deltas':outcome['new_deltas'],'safe_to_enable_live_orders':False}
    except Exception:
        if conn.in_transaction: conn.execute('ROLLBACK')
        raise
    finally: conn.close()

def audit_initial(cumulative_v160):
    if cumulative_v160.get('checkpoint_filled_qty')!=1 or _decimal(cumulative_v160.get('checkpoint_notional_usd'))!=Decimal('276.73'):
        raise CheckpointBlocked('INITIAL_CUMULATIVE_NOT_VERIFIED')
    return {'status':'V161_CHECKPOINT_ENGINE_AVAILABLE_READ_ONLY',
            'initial_order_no':'000042873','initial_qty':1,'initial_notional_usd':'276.73',
            'atomic_sqlite_engine_implemented':True,
            'checkpoint_database_written_by_live_check':False,
            'real_restart_checkpoint_verified':False,
            'live_partial_fill_verified':False,
            'broker_ack_authenticated':False,
            'safe_to_enable_live_orders':False,'broker_orders_sent':0,
            'reason':'SQLITE_ATOMIC_ENGINE_SYNTHETIC_TESTED; LIVE_CHECK_DOES_NOT_WRITE_BROKER_LEDGER'}
