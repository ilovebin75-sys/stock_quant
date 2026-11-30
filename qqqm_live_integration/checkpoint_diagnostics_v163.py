"""Read-only filesystem/SQLite diagnostics; no checkpoint creation, no order transport."""
from pathlib import Path
import sqlite3

EXPECTED = {'order_no','symbol','side','order_qty','filled_qty','notional_usd','version'}


def _inspect(path, table, required):
    p=Path(path)
    result={'file_exists':p.is_file(),'regular_file':p.is_file(),
            'sqlite_integrity_ok':False,'required_schema_present':False,
            'read_only':True,'row_count':None,'reason':None}
    if not p.exists():
        result['reason']='FILE_MISSING_NO_BOOTSTRAP'
        return result
    if not p.is_file() or p.is_symlink():
        result['reason']='UNSAFE_FILE_TYPE'
        return result
    try:
        with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=2) as con:
            con.execute('PRAGMA query_only=ON')
            result['sqlite_integrity_ok']=con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
            columns={r[1] for r in con.execute('PRAGMA table_info("'+table+'")')}
            result['required_schema_present']=required.issubset(columns)
            if result['sqlite_integrity_ok'] and result['required_schema_present']:
                result['row_count']=con.execute('SELECT COUNT(*) FROM "'+table+'"').fetchone()[0]
            else: result['reason']='INTEGRITY_OR_SCHEMA_INVALID'
    except (sqlite3.Error,OSError,ValueError):
        result['reason']='READ_ONLY_INSPECTION_FAILED'
    return result


def audit(journal_path, checkpoint_path, *, initial_order_no='000042873'):
    journal=_inspect(journal_path,'intents',{'intent_key','strategy_id','symbol','side','qty','state','broker_order_no','filled_qty'})
    checkpoint=_inspect(checkpoint_path,'cumulative_checkpoint_v161',EXPECTED)
    initial_present=False
    if checkpoint['sqlite_integrity_ok'] and checkpoint['required_schema_present']:
        try:
            p=Path(checkpoint_path)
            with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=2) as con:
                con.execute('PRAGMA query_only=ON')
                initial_present=con.execute('SELECT 1 FROM cumulative_checkpoint_v161 WHERE order_no=?',(initial_order_no,)).fetchone() is not None
        except (sqlite3.Error,OSError): pass
    return {'status':'V163_READ_ONLY_CHECKPOINT_PATH_AND_INTEGRITY_DIAGNOSTIC',
            'journal':journal,'checkpoint':checkpoint,
            'initial_order_checkpoint_present':initial_present,
            'checkpoint_database_written_by_live_check':False,
            'real_restart_recovery_verified':False,'real_partial_fill_verified':False,
            'safe_to_enable_live_orders':False,'broker_orders_sent':0,
            'reason':'PATH_AND_SCHEMA_DIAGNOSTICS_ONLY_NO_LIVE_RESTART_CERTIFICATION'}
