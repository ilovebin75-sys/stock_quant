"""Fail-closed, pure read-only V165 initial checkpoint preflight.

Never creates or modifies SQLite files, nor authorizes order transport.
"""
from decimal import Decimal, InvalidOperation

INITIAL_ORDER = '000042873'
INITIAL_COST = Decimal('276.73')


def audit(current, history, cumulative, journal_recovery, diagnostics, rehearsal):
    reasons = []
    if not isinstance(current, dict) or current.get('broker_qqqm_shares') != 1 or current.get('strategy_qqqm_shares') != 1 or current.get('broker_qqqm_available_shares') != 1:
        reasons.append('INITIAL_POSITION_MISMATCH')
    if not isinstance(current, dict) or current.get('order_journal_row_count') != 0 or current.get('initial_order_marker_present') is not True:
        reasons.append('STRATEGY_LEDGER_NOT_INITIAL_ONLY')
    if not isinstance(history, dict) or history.get('status') != 'BROKER_QQQM_HISTORY_MATCHED_INITIAL_LEDGER' or history.get('qqqm_orders') != 1 or history.get('unaccounted_orders') != 0:
        reasons.append('BROKER_HISTORY_NOT_INITIAL_ONLY')
    try:
        value = Decimal(str(cumulative['checkpoint_notional_usd']))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        value = None
    if (not isinstance(cumulative, dict) or cumulative.get('status') != 'V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED'
            or cumulative.get('order_no') != INITIAL_ORDER or cumulative.get('side') != 'BUY'
            or type(cumulative.get('order_qty')) is not int or cumulative['order_qty'] != 1
            or type(cumulative.get('checkpoint_filled_qty')) is not int or cumulative['checkpoint_filled_qty'] != 1
            or value != INITIAL_COST or not value.is_finite()):
        reasons.append('CUMULATIVE_INITIAL_FILL_NOT_AUTHENTICATED')
    if (not isinstance(journal_recovery, dict) or journal_recovery.get('status') != 'V158_READ_ONLY_JOURNAL_BROKER_AUDIT'
            or journal_recovery.get('initial_order_verified') is not True or journal_recovery.get('intent_count') != 0
            or journal_recovery.get('unresolved_issue_count') != 0):
        reasons.append('JOURNAL_RECOVERY_NOT_CLEAN')
    if not isinstance(diagnostics, dict):
        reasons.append('CHECKPOINT_DIAGNOSTICS_UNAVAILABLE')
    else:
        j = diagnostics.get('journal') or {}
        c = diagnostics.get('checkpoint') or {}
        if not all(j.get(k) is True for k in ('file_exists','regular_file','sqlite_integrity_ok','required_schema_present','read_only')) or j.get('row_count') != 0:
            reasons.append('JOURNAL_SQLITE_INTEGRITY_OR_SCHEMA_FAILED')
        if c.get('file_exists') is not False or c.get('reason') != 'FILE_MISSING_NO_BOOTSTRAP' or diagnostics.get('initial_order_checkpoint_present') is not False:
            reasons.append('CHECKPOINT_NOT_IN_EXPECTED_UNINITIALIZED_STATE')
    if (not isinstance(rehearsal, dict) or rehearsal.get('status') != 'V164_DISPOSABLE_INITIAL_BOOTSTRAP_RESTART_REHEARSAL_PASSED'
            or not all(rehearsal.get(k) is True for k in ('isolated_sqlite_bootstrap_verified','isolated_restart_duplicate_noop_verified','isolated_conflict_rollback_verified','temporary_database_cleaned'))
            or rehearsal.get('real_checkpoint_written') is not False):
        reasons.append('DISPOSABLE_REHEARSAL_NOT_VERIFIED')
    return {
        'status': 'V165_INITIAL_CHECKPOINT_PREFLIGHT_READ_ONLY_PASS' if not reasons else 'V165_INITIAL_CHECKPOINT_PREFLIGHT_BLOCKED',
        'initial_order_no': INITIAL_ORDER,
        'initial_position_shares': 1,
        'initial_cost_usd': str(INITIAL_COST),
        'preflight_conditions_passed': not reasons,
        'blocking_reasons': reasons,
        'real_checkpoint_file_expected_missing': True,
        'real_checkpoint_written': False,
        'real_journal_written': False,
        'real_strategy_ledger_written': False,
        'real_restart_recovery_verified': False,
        'real_partial_fill_verified': False,
        'broker_ack_authenticated': False,
        'settled_cash_verified': False,
        'fresh_executable_quote_verified': False,
        'loc_acceptance_verified': False,
        'safe_to_initialize_real_checkpoint_automatically': False,
        'safe_to_enable_live_orders': False,
        'broker_orders_sent': 0,
        'reason': 'READ_ONLY_PREFLIGHT_ONLY; MANUAL_REVIEW_AND_BACKUP_REQUIRED_BEFORE_ANY_REAL_CHECKPOINT_INITIALIZATION'
    }
