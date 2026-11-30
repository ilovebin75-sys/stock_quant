"""V166: inspect backup prerequisites without creating files or touching broker orders.

A PASS means the filesystem appears suitable for a separately authorized backup,
not that any backup was taken, verified, or approved for checkpoint bootstrap.
"""
from pathlib import Path
import os
import sqlite3
import stat
import shutil
from contextlib import closing

REQUIRED_LEDGER = {
    'initial_position': {'strategy_id', 'symbol', 'shares', 'average_cost_usd', 'source_order_no'},
    'order_journal_v56': {'intent_id', 'strategy_id', 'symbol', 'side', 'qty', 'state'},
}
REQUIRED_JOURNAL = {'intents': {'intent_key','strategy_id','symbol','side','qty','state','broker_order_no','filled_qty'}}


def _sqlite_probe(path, schema):
    result = {'exists': False, 'regular_file': False, 'sqlite_quick_check_ok': False,
              'required_schema_present': False, 'read_only': True, 'size_bytes': None,
              'reason': None}
    try:
        info = path.lstat()
    except FileNotFoundError:
        result['reason'] = 'FILE_MISSING'
        return result
    except OSError:
        result['reason'] = 'FILE_STAT_FAILED'
        return result
    result['exists'] = True
    if not stat.S_ISREG(info.st_mode):
        result['reason'] = 'NOT_REGULAR_FILE_OR_SYMLINK'
        return result
    result['regular_file'] = True
    result['size_bytes'] = info.st_size
    try:
        # immutable=1 avoids creation of -shm/-wal files during a read-only check.
        # Refuse live WAL sidecars: immutable reads would otherwise risk stale data.
        if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
            result['reason'] = 'ACTIVE_SQLITE_SIDECAR_REQUIRES_ONLINE_BACKUP_V167'
            return result
        uri = path.resolve(strict=True).as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as conn:
            conn.execute('PRAGMA query_only=ON')
            result['sqlite_quick_check_ok'] = conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
            if not result['sqlite_quick_check_ok']:
                result['reason'] = 'SQLITE_QUICK_CHECK_FAILED'
                return result
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, columns in schema.items():
                if table not in names:
                    result['reason'] = 'REQUIRED_TABLE_MISSING_' + table
                    return result
                observed = {row[1] for row in conn.execute('PRAGMA table_info("' + table + '")')}
                if not columns.issubset(observed):
                    result['reason'] = 'REQUIRED_COLUMNS_MISSING_' + table
                    return result
            result['required_schema_present'] = True
            if schema is REQUIRED_LEDGER:
                rows = conn.execute('SELECT strategy_id,symbol,shares,average_cost_usd,source_order_no FROM initial_position LIMIT 2').fetchall()
                if len(rows) != 1 or tuple(map(str, rows[0])) != ('qqqm_ab_01', 'QQQM', '1', '276.73', '000042873'):
                    result['reason'] = 'INITIAL_POSITION_NOT_EXACT_MATCH'
                    return result
                if conn.execute('SELECT COUNT(*) FROM order_journal_v56').fetchone()[0] != 0:
                    result['reason'] = 'STRATEGY_ORDER_JOURNAL_NOT_EMPTY'
                    return result
            else:
                if conn.execute('SELECT COUNT(*) FROM intents').fetchone()[0] != 0:
                    result['reason'] = 'DURABLE_JOURNAL_NOT_EMPTY'
                    return result
    except (sqlite3.Error, OSError, ValueError):
        result['reason'] = 'SQLITE_READ_FAILED'
        return result
    return result


def audit(preflight, ledger_path, journal_path, checkpoint_path, backup_dir):
    paths = [Path(p).expanduser() for p in (ledger_path, journal_path, checkpoint_path, backup_dir)]
    ledger, journal, checkpoint, backup = paths
    issues = []
    if not isinstance(preflight, dict) or preflight.get('preflight_conditions_passed') is not True:
        issues.append('V165_PREFLIGHT_NOT_PASSED')
    ledger_check = _sqlite_probe(ledger, REQUIRED_LEDGER)
    journal_check = _sqlite_probe(journal, REQUIRED_JOURNAL)
    for name, item in [('STRATEGY_LEDGER', ledger_check), ('DURABLE_JOURNAL', journal_check)]:
        if not (item['regular_file'] and item['sqlite_quick_check_ok'] and item['required_schema_present'] and item['reason'] is None):
            
            if item['reason'] != 'ACTIVE_SQLITE_SIDECAR_REQUIRES_ONLINE_BACKUP_V167':
                issues.append(name + '_' + (item['reason'] or 'UNVERIFIED'))
    # Never overwrite an existing checkpoint or backup. This is an inspection only.
    checkpoint_exists = checkpoint.is_symlink() or checkpoint.exists()
    if checkpoint_exists:
        issues.append('REAL_CHECKPOINT_ALREADY_EXISTS_NO_OVERWRITE')
    if backup.is_symlink():
        issues.append('BACKUP_DIRECTORY_SYMLINK_NOT_ALLOWED')
    elif backup.exists() and not backup.is_dir():
        issues.append('BACKUP_DESTINATION_NOT_DIRECTORY')
    elif backup.exists() and any(backup.iterdir()):
        issues.append('BACKUP_DIRECTORY_NOT_EMPTY_MANUAL_REVIEW')
    # Backup directory itself is intentionally not created by this command.
    parent = backup if backup.is_dir() else backup.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    parent_ready = parent.is_dir() and not parent.is_symlink() and os.access(parent, os.W_OK | os.X_OK)
    # Reject symlinked intermediate directories, even when the leaf does not exist.
    if any(p.is_symlink() for p in (backup, backup.parent, backup.parent.parent)):
        parent_ready = False
    if not parent_ready:
        issues.append('BACKUP_PARENT_NOT_EXISTING_WRITABLE_DIRECTORY')
    needed = 10 * 1024 * 1024 + 3 * sum((p.get('size_bytes') or 0) for p in (ledger_check, journal_check))
    available = None
    if parent_ready:
        try:
            available = shutil.disk_usage(parent).free
        except OSError:
            issues.append('BACKUP_DISK_SPACE_UNAVAILABLE')
        else:
            if available < needed:
                issues.append('BACKUP_DISK_SPACE_INSUFFICIENT')
    # A deterministic candidate name, no directory creation or file writing.
    candidates = [backup / 'qqqm_strategy_before_bootstrap.sqlite3', backup / 'qqqm_intents_before_bootstrap.sqlite3']
    if any(p.exists() or p.is_symlink() for p in candidates):
        issues.append('BACKUP_CANDIDATE_ALREADY_EXISTS_NO_OVERWRITE')
    return {
        'status': 'V166_BACKUP_READINESS_READ_ONLY_PASS' if not issues else 'V166_BACKUP_READINESS_BLOCKED',
        'backup_readiness_conditions_passed': not issues,
        'blocking_reasons': issues,
        'strategy_ledger': ledger_check, 'durable_journal': journal_check,
        'checkpoint_exists': checkpoint_exists,
        'backup_directory_exists': backup.is_dir() and not backup.is_symlink(),
        'backup_parent_writable': parent_ready,
        'estimated_required_free_bytes': needed,
        'available_free_bytes': available,
        'backup_files_created': False,
        'backup_verified_by_restore': False,
        'real_checkpoint_written': False,
        'real_journal_written': False,
        'real_strategy_ledger_written': False,
        'safe_to_initialize_real_checkpoint_automatically': False,
        'safe_to_enable_live_orders': False,
        'broker_orders_sent': 0,
        'reason': 'READ_ONLY_BACKUP_READINESS_ONLY; NO BACKUP, RESTORE TEST, CHECKPOINT INITIALIZATION OR LIVE ORDER AUTHORIZATION'
    }
