"""Isolated, disposable checkpoint bootstrap/restart rehearsal; never writes real ledgers.

Only the already-reconciled historical initial QQQM order is allowed. This does
NOT authenticate future broker ACKs, execution IDs, or real partial fills.
"""
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory
from durable_checkpoint_v161 import apply_snapshots, read_checkpoint, CheckpointBlocked

class RehearsalBlocked(ValueError):
    pass

INITIAL_ORDER = '000042873'
INITIAL_PRICE = Decimal('276.73')

def _assert_initial(cumulative, diagnostic):
    if not isinstance(cumulative, dict) or not isinstance(diagnostic, dict):
        raise RehearsalBlocked('INVALID_AUDIT_INPUT')
    try:
        notional = Decimal(str(cumulative['checkpoint_notional_usd']))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise RehearsalBlocked('INITIAL_NOTIONAL_INVALID') from None
    if (cumulative.get('status') != 'V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED'
            or cumulative.get('order_no') != INITIAL_ORDER
            or cumulative.get('side') != 'BUY'
            or type(cumulative.get('order_qty')) is not int or cumulative['order_qty'] != 1
            or type(cumulative.get('checkpoint_filled_qty')) is not int
            or cumulative['checkpoint_filled_qty'] != 1
            or not notional.is_finite() or notional != INITIAL_PRICE):
        raise RehearsalBlocked('INITIAL_BROKER_RECONCILIATION_REQUIRED')
    journal = diagnostic.get('journal')
    checkpoint = diagnostic.get('checkpoint')
    if not isinstance(journal, dict) or not isinstance(checkpoint, dict):
        raise RehearsalBlocked('DIAGNOSTICS_MISSING')
    if (not journal.get('sqlite_integrity_ok') or not journal.get('required_schema_present')
            or type(journal.get('row_count')) is not int or journal['row_count'] != 0):
        raise RehearsalBlocked('JOURNAL_NOT_EMPTY_OR_NOT_VERIFIED')
    if checkpoint.get('file_exists') or diagnostic.get('initial_order_checkpoint_present'):
        raise RehearsalBlocked('REAL_CHECKPOINT_EXISTS_REQUIRES_SEPARATE_REVIEW')
    if checkpoint.get('reason') != 'FILE_MISSING_NO_BOOTSTRAP':
        raise RehearsalBlocked('CHECKPOINT_STATE_UNEXPECTED')

def audit(cumulative, diagnostic):
    """Write only to TemporaryDirectory; compare simulated reboot and rollback."""
    _assert_initial(cumulative, diagnostic)
    snapshot = {'ord_no': INITIAL_ORDER, 'stk_cd': 'QQQM', 'slby_tp_nm': '매수',
                'cntr_qty': '1', 'cntr_uv': str(INITIAL_PRICE)}
    try:
        with TemporaryDirectory(prefix='qqqm_v164_isolated_') as directory:
            db = Path(directory) / 'rehearsal.sqlite3'
            first = apply_snapshots(db, [snapshot], order_no=INITIAL_ORDER,
                                    order_qty=1, expected_version=-1)
            if first['status'] != 'ATOMIC_CHECKPOINT_COMMITTED' or first['version'] != 0:
                raise RehearsalBlocked('INITIAL_BOOTSTRAP_FAILED')
            # Separate SQLite connections simulate process restart.
            before = read_checkpoint(db, INITIAL_ORDER)
            duplicate = apply_snapshots(db, [snapshot], order_no=INITIAL_ORDER,
                                        order_qty=1, expected_version=before['version'])
            after = read_checkpoint(db, INITIAL_ORDER)
            if (duplicate['status'] != 'UNCHANGED_DUPLICATE_SNAPSHOT'
                    or before != after or after['filled_qty'] != 1
                    or Decimal(after['notional_usd']) != INITIAL_PRICE):
                raise RehearsalBlocked('RESTART_IDEMPOTENCE_FAILED')
            # Rejected conflicting cumulative average must not alter committed state.
            conflicting = dict(snapshot, cntr_uv='277.73')
            try:
                apply_snapshots(db, [conflicting], order_no=INITIAL_ORDER,
                                order_qty=1, expected_version=after['version'])
            except CheckpointBlocked:
                pass
            else:
                raise RehearsalBlocked('CONFLICT_NOT_BLOCKED')
            if read_checkpoint(db, INITIAL_ORDER) != after:
                raise RehearsalBlocked('REJECTED_WRITE_CHANGED_CHECKPOINT')
        # TemporaryDirectory has been removed at this point.
        if db.exists():
            raise RehearsalBlocked('TEMP_DATABASE_NOT_CLEANED')
    except (CheckpointBlocked, OSError) as exc:
        raise RehearsalBlocked('ISOLATED_REHEARSAL_FAILED') from exc
    return {
        'status': 'V164_DISPOSABLE_INITIAL_BOOTSTRAP_RESTART_REHEARSAL_PASSED',
        'historical_order_no': INITIAL_ORDER,
        'rehearsal_initial_qty': 1,
        'rehearsal_initial_notional_usd': str(INITIAL_PRICE),
        'isolated_sqlite_bootstrap_verified': True,
        'isolated_restart_duplicate_noop_verified': True,
        'isolated_conflict_rollback_verified': True,
        'temporary_database_cleaned': True,
        'real_strategy_ledger_written': False,
        'real_journal_written': False,
        'real_checkpoint_written': False,
        'real_restart_recovery_verified': False,
        'real_partial_fill_verified': False,
        'broker_ack_authenticated': False,
        'safe_to_enable_live_orders': False,
        'broker_orders_sent': 0,
        'reason': 'DISPOSABLE_SQLITE_REHEARSAL_ONLY; LIVE_CHECK_NEVER_BOOTSTRAPS_REAL_CHECKPOINT'
    }
