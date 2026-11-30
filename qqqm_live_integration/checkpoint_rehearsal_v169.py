"""V169: verified V167 backup + V168 guard, isolated checkpoint bootstrap only.

Never initializes real checkpoint or sends orders. Does not change real ledgers.
"""
import argparse
import json
from pathlib import Path
from prebootstrap_verify_v168 import audit as verify_v168
from bootstrap_rehearsal_v164 import audit as rehearsal_v164, RehearsalBlocked


def audit(base, backup_dir):
    result = {
        'status':'V169_ISOLATED_CHECKPOINT_REHEARSAL_BLOCKED',
        'blocking_reasons':[], 'v168_backup_verified':False,
        'isolated_bootstrap_verified':False,
        'isolated_restart_duplicate_noop_verified':False,
        'isolated_conflict_rollback_verified':False,
        'real_checkpoint_written':False,
        'real_strategy_ledger_written':False,
        'real_journal_written':False,
        'broker_orders_sent':0,
        'live_orders_enabled':False,
        'safe_to_enable_live_orders':False,
        'safe_to_initialize_real_checkpoint_automatically':False,
    }
    verified=verify_v168(base,backup_dir)
    if verified.get('status')!='V168_PREBOOTSTRAP_READ_ONLY_VERIFIED' or verified.get('blocking_reasons'):
        result['blocking_reasons']=['V168_'+str(x) for x in verified.get('blocking_reasons',[])] or ['V168_NOT_VERIFIED']
        return result
    result['v168_backup_verified']=True
    # V168 validates the original initial position, two empty journals, and missing real checkpoint.
    # This isolated rehearsal is NOT a new authenticated broker history query.
    cumulative={'status':'V160_INITIAL_CUMULATIVE_SNAPSHOT_READ_ONLY_VERIFIED',
                'order_no':'000042873','side':'BUY','order_qty':1,
                'checkpoint_filled_qty':1,'checkpoint_notional_usd':'276.73'}
    diagnostic={'journal':{'sqlite_integrity_ok':True,'required_schema_present':True,'row_count':0},
                'checkpoint':{'file_exists':False,'reason':'FILE_MISSING_NO_BOOTSTRAP'},
                'initial_order_checkpoint_present':False}
    try:
        rehearsal=rehearsal_v164(cumulative,diagnostic)
        if rehearsal.get('status')!='V164_DISPOSABLE_INITIAL_BOOTSTRAP_RESTART_REHEARSAL_PASSED' or not rehearsal.get('temporary_database_cleaned'):
            raise RehearsalBlocked('ISOLATED_REHEARSAL_NOT_VERIFIED')
    except (RehearsalBlocked, OSError, ValueError) as exc:
        result['blocking_reasons'].append('ISOLATED_REHEARSAL_'+str(exc))
        return result
    result.update(status='V169_VERIFIED_BACKUP_ISOLATED_CHECKPOINT_REHEARSAL_PASSED',
                  isolated_bootstrap_verified=True,
                  isolated_restart_duplicate_noop_verified=True,
                  isolated_conflict_rollback_verified=True,
                  temporary_database_cleaned=True,
                  historical_initial_order='000042873',
                  initial_shares=1, initial_notional_usd='276.73',
                  reason='BACKUP_REVERIFIED_AND_TEMPORARY_CHECKPOINT_TESTED; REAL_CHECKPOINT_NOT_INITIALIZED')
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--rehearse-checkpoint-v169',action='store_true',required=True)
    parser.add_argument('--base',default=str(Path.home()/'stock_quant'))
    parser.add_argument('--backup-dir',required=True)
    args=parser.parse_args()
    result=audit(args.base,args.backup_dir)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if result['blocking_reasons']: raise SystemExit(2)

if __name__=='__main__': main()
