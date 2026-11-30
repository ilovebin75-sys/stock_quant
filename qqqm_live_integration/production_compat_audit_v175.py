#!/usr/bin/env python3
"""V175 production schema compatibility audit: SELECT-only, no broker access.
Never invokes CLI, initialize, reserve, checkpoint apply or SQL writes.
"""
import argparse, json, sqlite3
from pathlib import Path
from decimal import Decimal

JOURNAL_COLS={'intent_key','strategy_id','symbol','trading_day','slot','side','qty','state','broker_order_no','filled_qty','created_utc','updated_utc'}
CHECKPOINT_COLS={'order_no','symbol','side','order_qty','filled_qty','notional_usd','version'}

def _read_db(path, table, required):
    if path.is_symlink() or not path.is_file(): raise ValueError('DB_MISSING_OR_SYMLINK')
    # mode=ro: never creates a missing DB. Existing SQLite WAL is read consistently.
    con=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)
    try:
        con.execute('PRAGMA query_only=ON')
        cols={r[1] for r in con.execute('PRAGMA table_info('+table+')')}
        if not required <= cols: raise ValueError('SCHEMA_MISSING:'+','.join(sorted(required-cols)))
        # No PRAGMA integrity_check on potentially large production ledger.
        return con.execute('SELECT * FROM '+table).description, con.execute('SELECT * FROM '+table).fetchall()
    finally: con.close()

def audit(base):
    base=Path(base).expanduser()
    result={'status':'V175_PRODUCTION_READ_ONLY_COMPATIBILITY_BLOCKED','blocking_reasons':[],
        'journal_schema_compatible':False,'checkpoint_verified':False,
        'existing_intents_count':None,'unresolved_intents_count':None,
        'v174_key_mapping_compatible':False,'initial_order_no':'000042873',
        'real_journal_written':False,'real_checkpoint_written':False,'broker_orders_sent':0,
        'broker_ack_authenticated':False,'broker_reconciliation_verified':False,
        'execution_level_fills_verified':False,'settled_cash_verified':False,
        'fresh_executable_quote_verified':False,'loc_cutoff_verified':False,
        'live_orders_enabled':False,'safe_to_enable_live_orders':False}
    jp=base/'qqqm_live_integration/state/qqqm_intents_v144.sqlite3'
    cp=base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
    try:
        desc,rows=_read_db(jp,'intents',JOURNAL_COLS)
        keys=[d[0] for d in desc]
        intents=[dict(zip(keys,r)) for r in rows]
        result['existing_intents_count']=len(intents)
        result['unresolved_intents_count']=sum(x['state'] in ('RESERVED','ACKED','UNKNOWN','PARTIAL') for x in intents)
        if any(x['strategy_id']!='qqqm_ab_01' or x['symbol']!='QQQM' or x['intent_key']!=f"qqqm_ab_01:{x['trading_day']}:{x['slot']}" for x in intents):
            raise ValueError('JOURNAL_INTENT_KEY_OR_IDENTITY_MISMATCH')
        if len({(x['trading_day'],x['slot']) for x in intents})!=len(intents):
            raise ValueError('DUPLICATE_JOURNAL_SLOT')
        if any(x['state'] not in ('RESERVED','ACKED','UNKNOWN','PARTIAL','FILLED','CANCELLED','REJECTED','RECONCILED') for x in intents):
            raise ValueError('UNKNOWN_JOURNAL_STATE')
        result['journal_schema_compatible']=True
        result['v174_key_mapping_compatible']=True  # structural only, no production bridge rows written
        if result['unresolved_intents_count']:
            result['blocking_reasons'].append('UNRESOLVED_JOURNAL_INTENTS_REQUIRE_BROKER_RECONCILIATION')
    except (ValueError,sqlite3.Error,OSError) as e:
        result['blocking_reasons'].append('JOURNAL_'+str(e))
    try:
        desc,rows=_read_db(cp,'cumulative_checkpoint_v161',CHECKPOINT_COLS)
        keys=[d[0] for d in desc]
        checkpoints=[dict(zip(keys,r)) for r in rows]
        if len(checkpoints)!=1: raise ValueError('EXPECTED_ONE_INITIAL_CHECKPOINT')
        c=checkpoints[0]
        if (c['order_no'],c['symbol'],c['side'],c['order_qty'],c['filled_qty'],c['version'])!=('000042873','QQQM','BUY',1,1,0):
            raise ValueError('INITIAL_CHECKPOINT_IDENTITY_MISMATCH')
        if Decimal(str(c['notional_usd']))!=Decimal('276.73'):
            raise ValueError('INITIAL_CHECKPOINT_NOTIONAL_MISMATCH')
        result['checkpoint_verified']=True
    except (ValueError,sqlite3.Error,OSError,ArithmeticError) as e:
        result['blocking_reasons'].append('CHECKPOINT_'+str(e))
    if result['journal_schema_compatible'] and result['checkpoint_verified'] and not result['blocking_reasons']:
        result['status']='V175_PRODUCTION_READ_ONLY_COMPATIBILITY_VERIFIED'
    result['next_required']='Authenticated broker ACK and order reconciliation, execution-level fills, settled cash, fresh executable quote, LOC cutoff; no live authorization'
    return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--audit-production-compat-v175',required=True,action='store_true')
    ap.add_argument('--base',default=str(Path.home()/'stock_quant'))
    args=ap.parse_args()
    result=audit(args.base)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result['status']!='V175_PRODUCTION_READ_ONLY_COMPATIBILITY_VERIFIED':raise SystemExit(2)
if __name__=='__main__':main()
